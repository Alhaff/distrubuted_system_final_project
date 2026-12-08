#!/usr/bin/env bash
# E7: втрата цілого DC під навантаженням (PLAN.md розділ 6, GENERATION_PLAN.md 4.14, ARCHITECTURE.md 6.5).
#   experiments/E7.sh <dc>        dc, який відрізаємо (dc-a або dc-b; dc-c з coordinator зупиняє все)
# Відмова = розділ мережі: на VM DC правила iptables (raw) відкидають увесь трафік tailscale0, контейнери
# працюють далі. Зняття правил заплановане на VM через systemd-run на PART_S с, тож розділ знімається сам,
# навіть коли ssh до VM уже не проходить (ssh теж іде через tailnet).
# Кожен повтор:
#   0. підготовка: якщо на DC немає primary шарда, плановий tools/failover.sh повертає його туди;
#      tools/set_sync.sh on (synchronous_standby_names = '*').
#   1. regions.js DURATION з k6 --out csv; через PART_AT с розділ.
#   2. одразу реакція оператора: set_sync.sh off (інакше COMMIT на primary, чий standby у втраченому DC,
#      чекає вічно; coordinator теж, якщо його standby там), потім failover.sh <шард> --no-kill --no-rejoin.
#   3. після повернення мережі: failover.sh <шард> --rejoin-only (pg_basebackup з нового primary), set_sync.sh on.
#   4. checker (make regions), Prometheus query_range, обробка CSV (tools/e7_windows.py).
# Reset і seed не робимо (з клієнта reset VM неможливий): стан відновлює крок 3, записано в config.
# Env: INVENTORY (deploy/inventory.yml), REMOTE_SSH (azureuser), LOAD_DC (client), REPS (3), START (1),
#      RATE (5), DURATION (6m), PART_AT (90), PART_S (150), FOREIGN_SHARE (0.2), PAUSE_S (30).
set -u
TARGET=${1:-}
case "$TARGET" in dc-a|dc-b) ;; *) echo "використання: $0 dc-a|dc-b" >&2; exit 2 ;; esac
cd "$(dirname "$0")/.."
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
export REMOTE_SSH=${REMOTE_SSH:-azureuser}
export LOAD_DC=${LOAD_DC:-client}
REPS=${REPS:-3}; START=${START:-1}; RATE=${RATE:-5}; DURATION=${DURATION:-6m}; PART_AT=${PART_AT:-90}
PART_S=${PART_S:-150}; FOREIGN_SHARE=${FOREIGN_SHARE:-0.2}; PAUSE_S=${PAUSE_S:-30}
. tools/citus_lib.sh
PLAN="python3 deploy/plan.py $INVENTORY"
OUT=results/E7/$TARGET
mkdir -p "$OUT"
SFX=""; [ "$START" -gt 1 ] && SFX="-from$START"
ms() { date +%s%3N; }
say() { echo "[$(date '+%F %T')] $*"; }
get() { $PLAN --get "$1" --local; }
key() { echo "$1" | tr a-z- A-Z_; }
MEMBERS=$(get MONGO_RS_MEMBERS)
PROM=$(get "$(key "$($PLAN --role obs | awk '{print $1}')")_PROMETHEUS_ADDR")
ROUTER=$(get "$(key "$($PLAN --role edge | awk '{print $1}')")_ROUTER_ADDR")
THOST=$(get "$(key "$TARGET")_HOST")
TEDGE=$(get "$(key "$TARGET")_EDGE_ADDR")
HOSTS=$(python3 -c 'import sys, yaml; print(*[d["host"] for d in yaml.safe_load(open(sys.argv[1]))["dcs"] if d.get("db", True)])' "$INVENTORY")
# primary і standby кожної групи (шарда) з метаданих і пар plan.py
primary_of() { sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0 ORDER BY groupid OFFSET $(($1 - 1)) LIMIT 1"; }
NSHARDS=$(sql "SELECT count(*) FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0")
shard_on_target() {  # номер шарда, чий primary на хості TARGET (перший), або порожньо
  local n; for n in $(seq "$NSHARDS"); do [ "$(primary_of "$n" | cut -d: -f1)" = "$THOST" ] && { echo "$n"; return; }; done
}
standby_on_target() {  # номер шарда, чий standby на хості TARGET
  local n a b p; for n in $(seq "$NSHARDS"); do
    a=$(plan_get "SHARD_${n}_PRIMARY_ADDR"); b=$(plan_get "SHARD_${n}_STANDBY_ADDR"); p=$(primary_of "$n")
    for x in $a $b; do [ "$x" != "$p" ] && [ "${x%:*}" = "$THOST" ] && { echo "$n"; return; }; done
  done
}
layout() { local n; for n in $(seq "$NSHARDS"); do printf 'шард %s primary %s; ' "$n" "$(primary_of "$n")"; done; echo; }

{
  echo "date: $(date -Is)"; echo "git: $(git rev-parse HEAD) $(git status --porcelain | wc -l) змінених файлів"
  echo "target: $TARGET ($THOST)  REPS=$REPS START=$START RATE=$RATE/DC DURATION=$DURATION PART_AT=${PART_AT}s PART_S=${PART_S}s FOREIGN_SHARE=$FOREIGN_SHARE"
  echo "розділ: iptables -t raw DROP на tailscale0 (in і out) на VM $TARGET; реакція оператора одразу"
  echo "load: k6 на $LOAD_DC ($(hostname)), reset і seed не виконувались"
  echo "plan_cache_mode (coordinator): $(sql "SHOW plan_cache_mode")"
  echo "--- inventory"; grep -vE '^\s*(#|$)' "$INVENTORY"
  echo "--- tailscale ping з клієнта"; for h in $HOSTS; do echo "$h $(tailscale ping -c 3 "$h" 2>&1 | tail -1)"; done
  echo "--- розклад на старті: $(layout)"
  echo "--- REDIS_QUEUE_ADDR=$(get REDIS_QUEUE_ADDR) COORD_ADDR=$(get COORD_ADDR) COORD_STANDBY_ADDR=$(get COORD_STANDBY_ADDR) KAFKA_ADDR=$(get KAFKA_ADDR)"
  echo "--- rs0: $MEMBERS primary $(MONGO_RS_MEMBERS=$MEMBERS .venv/bin/python tools/mongo_primary.py)"
} > "$OUT/config$SFX.txt" 2>&1
.venv/bin/python tools/trip_groups.py "$(get COORD_ADDR)" "$ROUTER" > "$OUT/trip_groups.json"

( echo "ts_ms,host,name,cpu,mem"
  while :; do
    t=$(ms)
    for h in $HOSTS; do
      timeout 15 bash -c ". tools/citus_lib.sh; ctr $h stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}'" 2>/dev/null | sed "s/^/$t,$h,/" &
    done; wait; sleep 5
  done ) > "$OUT/stats$SFX.csv" &
STATS_PID=$!
trap 'kill $STATS_PID 2>/dev/null' EXIT

partition() {  # $1 = секунд розділу. Обидві дії плануються на VM (systemd-run), ssh повертається одразу:
  # після DROP на OUTPUT відповідь ssh уже не дійшла б. Розділ починається через 1 с після виклику.
  local add="iptables -t raw -I PREROUTING -i tailscale0 -j DROP; iptables -t raw -I OUTPUT -o tailscale0 -j DROP"
  local del="iptables -t raw -D PREROUTING -i tailscale0 -j DROP; iptables -t raw -D OUTPUT -o tailscale0 -j DROP"
  timeout 20 ssh -o BatchMode=yes -o ConnectTimeout=5 "$REMOTE_SSH@$THOST" \
    "u=e7-\$(date +%s); sudo systemd-run --quiet --timer-property=AccuracySec=100ms --on-active=$((1 + $1)) --unit=\$u-heal /bin/sh -c '$del' && \
     sudo systemd-run --quiet --timer-property=AccuracySec=100ms --on-active=1 --unit=\$u-cut /bin/sh -c '$add' && echo scheduled" 2>&1
}
edge_ok() { [ "$(curl -s -m 3 -o /dev/null -w '%{http_code}' "http://$TEDGE/api/trips/101")" = 200 ]; }
step() {  # step <назва> <лог> <команда...>: друкує тривалість у мс у events
  local name=$1 log=$2; shift 2; local t0; t0=$(ms)
  "$@" > "$log" 2>&1; local rc=$?
  echo "$name start_ms=$t0 dur_ms=$(( $(ms) - t0 )) rc=$rc" >> "$d/events"
}

for i in $(seq "$START" "$REPS"); do
  d=$OUT/run$i; rm -rf "$d"; mkdir -p "$d"; : > "$d/events"
  say "повтор $i/$REPS: розділ $TARGET"
  # 0. підготовка: на TARGET має бути primary рівно одного шарда. Зайві primary (після попередніх
  #    failover обидва могли опинитись в одному DC) плановим failover переносимо з TARGET.
  first=$(shard_on_target)
  for n in $(seq "$NSHARDS"); do
    [ "$n" = "$first" ] && continue
    if [ "$(primary_of "$n" | cut -d: -f1)" = "$THOST" ]; then
      say "підготовка: плановий failover шарда $n з $TARGET"
      tools/failover.sh "$n" > "$d/prep_away_$n.log" 2>&1 || { say "підготовка FAIL, див. $d/prep_away_$n.log"; exit 1; }
    fi
  done
  if [ -z "$(shard_on_target)" ]; then
    n=$(standby_on_target)
    [ -n "$n" ] || { say "на $TARGET немає ні primary, ні standby шарда"; exit 1; }
    say "підготовка: плановий failover шарда $n на $TARGET"
    tools/failover.sh "$n" > "$d/prep_failover.log" 2>&1 || { say "підготовка FAIL, див. $d/prep_failover.log"; exit 1; }
  fi
  N=$(shard_on_target)
  tools/set_sync.sh on > "$d/sync_on_before.log" 2>&1
  echo "lost_shard $N" >> "$d/events"
  echo "розклад: $(layout)" > "$d/layout"; cat "$d/sync_on_before.log" >> "$d/layout"
  curl -s -m 5 "http://$ROUTER/routes" > "$d/routes.json"
  echo "rs0 до: $(MONGO_RS_MEMBERS=$MEMBERS .venv/bin/python tools/mongo_primary.py)" > "$d/mongo.log"

  t_start=$(ms)
  make regions RATE="$RATE" DURATION="$DURATION" FOREIGN_SHARE="$FOREIGN_SHARE" \
    K6_ARGS="--out csv=fileName=/results/E7/$TARGET/run$i/k6.csv,timeFormat=unix_milli" > "$d/regions.log" 2>&1 &
  k6_pid=$!
  sleep "$PART_AT"

  # 1. розділ
  partition "$PART_S" > "$d/partition.log"
  t_part=$(( $(ms) + 1000 )); echo "$t_part" > "$d/part_ms"; sleep 1
  # окреме опитування edge TARGET: справжній момент повернення мережі незалежно від кроків оператора
  ( sleep 3; until edge_ok; do sleep 1; done; echo "heal at_ms=$(ms)" >> "$d/events" ) &
  heal_pid=$!
  echo "partition start_ms=$t_part heal_planned_ms=$((t_part + PART_S * 1000))" >> "$d/events"
  # 2. реакція оператора
  step sync_off "$d/sync_off.log" tools/set_sync.sh off
  step failover "$d/failover.log" tools/failover.sh "$N" --no-kill --no-rejoin
  grep -E 'ПРОСТІЙ|promote|citus_update_node за|таймаут|скасовано' "$d/failover.log"
  sleep 15; echo "rs0 через 15 с після розділу: $(MONGO_RS_MEMBERS=$MEMBERS WAIT_S=10 .venv/bin/python tools/mongo_primary.py)" >> "$d/mongo.log"
  # 3. повернення мережі (правила знімає systemd-run на VM)
  wait "$heal_pid"
  t_heal=$(grep -o 'heal at_ms=[0-9]*' "$d/events" | cut -d= -f2)
  say "мережа $TARGET повернулась через $(( (t_heal - t_part) / 1000 )) с"
  step rejoin "$d/rejoin.log" tools/failover.sh "$N" --rejoin-only
  grep -E 'rejoin за|таймаут' "$d/rejoin.log"
  step sync_on "$d/sync_on_after.log" tools/set_sync.sh on
  echo "full_state at_ms=$(ms)" >> "$d/events"
  echo "rs0 після: $(MONGO_RS_MEMBERS=$MEMBERS .venv/bin/python tools/mongo_primary.py)" >> "$d/mongo.log"

  wait "$k6_pid"; t_end=$(ms)
  cp results/regions/summary.json results/regions/k6.log "$d/" 2>/dev/null
  sed -n '/^Invariant Checker/,$p' "$d/regions.log" | grep -E '^\s*\[|orders:|payments:|Порушень' > "$d/checker.txt"
  grep -c '\[FAIL' "$d/checker.txt" | sed 's/^/checker FAIL: /'
  for q in 'sum by (dc, route, code) (rate(http_requests_total{code=~"5.."}[30s]))' \
           'histogram_quantile(0.95, sum by (dc, le) (rate(projector_lag_seconds_bucket[30s])))' \
           'max by (dc, pg_role) (pg_replication_lag_seconds)' \
           'sum by (dc) (admission_queue_length)'; do
    curl -s -G "http://$PROM/api/v1/query_range" --data-urlencode "query=$q" \
      --data-urlencode "start=$((t_start / 1000))" --data-urlencode "end=$((t_end / 1000))" --data-urlencode step=5
    echo
  done > "$d/prom.jsonl"
  .venv/bin/python tools/e7_windows.py "$d" > "$d/windows.md" 2>&1
  sed -n 2,3p "$d/windows.md"
  gzip -f "$d/k6.csv" 2>/dev/null
  [ "$i" -lt "$REPS" ] && sleep "$PAUSE_S"
done
.venv/bin/python tools/e7_windows.py --summary "$OUT" > "$OUT/summary_runs.md" 2>&1
say "готово: $OUT/summary_runs.md"
