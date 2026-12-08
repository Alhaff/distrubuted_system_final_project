#!/usr/bin/env bash
# E6: відмова вузла БД під навантаженням (PLAN.md розділ 6, GENERATION_PLAN.md 4.14).
#   experiments/E6.sh pg|mongo
# pg:    kill primary worker шарда SHARD, одразу tools/failover.sh SHARD (promote, citus_update_node, rejoin).
#        SHARD лишається тим самим, тож primary по черзі переходить між двома DC пари.
# mongo: kill (stop -t 0) primary rs0, без ручних дій чекаємо нового primary; через MONGO_DOWN_S старий
#        контейнер стартує знову і має стати SECONDARY.
# Кожен повтор: regions.js DURATION з k6 --out csv, відмова через KILL_AT с після старту, після k6 checker
# (make regions), обробка CSV вікнами по 10 с (tools/e6_windows.py), Prometheus query_range за час прогону.
# Протягом усього експерименту docker stats з кожного хоста DC кожні 5 с (stats.csv).
# Reset і seed не робимо: з клієнта reset VM неможливий, дані ті, що є (записано в config.txt).
# Env: INVENTORY (deploy/inventory.yml), REMOTE_SSH (azureuser), LOAD_DC (client), REPS (5), RATE (5),
#      DURATION (4m), KILL_AT (90), FOREIGN_SHARE (0.2), SHARD (1), MONGO_DOWN_S (60), PAUSE_S (30),
#      START (1; номер першого повтору, напр. START=5 REPS=5 дозапускає лише run5).
set -u
MODE=${1:-}
case "$MODE" in pg|mongo) ;; *) echo "використання: $0 pg|mongo" >&2; exit 2 ;; esac
cd "$(dirname "$0")/.."
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
export REMOTE_SSH=${REMOTE_SSH:-azureuser}
export LOAD_DC=${LOAD_DC:-client}
REPS=${REPS:-5}; START=${START:-1}; RATE=${RATE:-5}; DURATION=${DURATION:-4m}; KILL_AT=${KILL_AT:-90}
FOREIGN_SHARE=${FOREIGN_SHARE:-0.2}; SHARD=${SHARD:-1}; MONGO_DOWN_S=${MONGO_DOWN_S:-60}; PAUSE_S=${PAUSE_S:-30}
. tools/citus_lib.sh
PLAN="python3 deploy/plan.py $INVENTORY"
OUT=results/E6/$MODE
mkdir -p "$OUT"
SFX=""; [ "$START" -gt 1 ] && SFX="-from$START"  # дозапуск повторів: config і stats окремо, run1..run<START-1> не чіпаємо
ms() { date +%s%3N; }
say() { echo "[$(date '+%F %T')] $*"; }
get() { $PLAN --get "$1" --local; }
MEMBERS=$(get MONGO_RS_MEMBERS)
PROM=$(get "$(echo "$($PLAN --role obs | awk '{print $1}')" | tr a-z- A-Z_)_PROMETHEUS_ADDR")
ROUTER=$(get "$(echo "$($PLAN --role edge | awk '{print $1}')" | tr a-z- A-Z_)_ROUTER_ADDR")
HOSTS=$(python3 -c 'import sys, yaml; print(*[d["host"] for d in yaml.safe_load(open(sys.argv[1]))["dcs"] if d.get("db", True)])' "$INVENTORY")
dc_of_host() { python3 -c 'import sys, yaml; print(next(d["name"] for d in yaml.safe_load(open(sys.argv[1]))["dcs"] if d["host"] == sys.argv[2]))' "$INVENTORY" "$1"; }

# config.txt: версія, інвентар, параметри, RTT, стан реплікації
{
  echo "date: $(date -Is)"; echo "git: $(git rev-parse HEAD) $(git status --porcelain | wc -l) змінених файлів"
  echo "mode: $MODE  REPS=$REPS RATE=$RATE/DC DURATION=$DURATION KILL_AT=${KILL_AT}s FOREIGN_SHARE=$FOREIGN_SHARE SHARD=$SHARD MONGO_DOWN_S=$MONGO_DOWN_S"
  echo "load: k6 на $LOAD_DC ($(hostname)), reset і seed не виконувались (дані після попередніх прогонів)"
  echo "hosts DC: $HOSTS"
  echo "--- inventory"; grep -vE '^\s*(#|$)' "$INVENTORY"
  echo "--- tailscale ping з клієнта"
  for h in $HOSTS; do echo "$h $(tailscale ping -c 3 "$h" 2>&1 | tail -1)"; done
  echo "--- PG: synchronous_standby_names і реплікація на primary"
  for a in $(sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' ORDER BY groupid"); do
    echo "$a sync='$(sql_at "$a" "SHOW synchronous_standby_names")' $(sql_at "$a" "SELECT coalesce(string_agg(application_name || ' ' || sync_state, ', '), '-') FROM pg_stat_replication")"
  done
  echo "plan_cache_mode (coordinator): $(sql "SHOW plan_cache_mode")"
  echo "--- rs0: MONGO_RS_MEMBERS=$MEMBERS primary $(MONGO_RS_MEMBERS=$MEMBERS .venv/bin/python tools/mongo_primary.py)"
} > "$OUT/config$SFX.txt" 2>&1

# рейс -> groupid Citus (шард), для обробки: groupid при failover не змінюється, на відміну від DC
echo "$SHARD" > "$OUT/shard"
.venv/bin/python tools/trip_groups.py "$(get COORD_ADDR)" "$ROUTER" > "$OUT/trip_groups.json"

# docker stats з хостів DC кожні 5 с
( echo "ts_ms,host,name,cpu,mem"
  while :; do
    t=$(ms)
    for h in $HOSTS; do
      ctr "$h" stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' 2>/dev/null | sed "s/^/$t,$h,/" &
    done; wait; sleep 5
  done ) > "$OUT/stats$SFX.csv" &
STATS_PID=$!
trap 'kill $STATS_PID 2>/dev/null' EXIT

mongo_ctr_of() {  # контейнер, що публікує порт адреси члена rs0
  ctr "$1" ps --format '{{.Names}} {{.Ports}}' | awk -v q=":${1##*:}->" 'index($0, q) {print $1; exit}'
}

for i in $(seq "$START" "$REPS"); do
  d=$OUT/run$i; rm -rf "$d"; mkdir -p "$d"
  say "повтор $i/$REPS ($MODE)"
  curl -s -m 5 "http://$ROUTER/routes" > "$d/routes.json"
  if [ "$MODE" = pg ]; then
    target=$(sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0 ORDER BY groupid OFFSET $((SHARD - 1)) LIMIT 1")
  else
    target=$(MONGO_RS_MEMBERS=$MEMBERS .venv/bin/python tools/mongo_primary.py)
  fi
  echo "target $target $(dc_of_host "${target%:*}")" > "$d/target"
  t_start=$(ms)
  make regions RATE="$RATE" DURATION="$DURATION" FOREIGN_SHARE="$FOREIGN_SHARE" \
    K6_ARGS="--out csv=fileName=/results/E6/$MODE/run$i/k6.csv,timeFormat=unix_milli" > "$d/regions.log" 2>&1 &
  k6_pid=$!
  sleep "$KILL_AT"
  t_kill=$(ms); echo "$t_kill" > "$d/kill_ms"
  if [ "$MODE" = pg ]; then
    tools/failover.sh "$SHARD" > "$d/failover.log" 2>&1; echo "rc=$?" >> "$d/failover.log"
    k=$(grep -o 'kill_ms=[0-9]*' "$d/failover.log" | cut -d= -f2); [ -n "$k" ] && echo "$k" > "$d/kill_ms"
    grep -E 'ПРОСТІЙ|promote|citus_update_node за|rejoin за|таймаут' "$d/failover.log"
  else
    p=$target; c=$(mongo_ctr_of "$p")
    t_kill=$(ms); echo "$t_kill" > "$d/kill_ms"
    ctr "$p" stop -t 0 "$c" >/dev/null
    echo "stop $c ($p) kill_ms=$t_kill" > "$d/mongo.log"
    newp=$(MONGO_RS_MEMBERS=$MEMBERS WAIT_S=120 .venv/bin/python tools/mongo_primary.py)
    t_new=$(ms)
    while [ "$newp" = "$p" ]; do sleep 0.2; newp=$(MONGO_RS_MEMBERS=$MEMBERS WAIT_S=120 .venv/bin/python tools/mongo_primary.py); t_new=$(ms); done
    echo "new primary $newp за $((t_new - t_kill)) мс" | tee -a "$d/mongo.log"
    sleep $(( MONGO_DOWN_S - (t_new - t_kill) / 1000 > 0 ? MONGO_DOWN_S - (t_new - t_kill) / 1000 : 0 ))
    ctr "$p" start "$c" >/dev/null; t_st=$(ms)
    st=""
    for _ in $(seq 120); do
      st=$(.venv/bin/python - "$p" <<'EOF' 2>/dev/null
import sys, pymongo
c = pymongo.MongoClient(sys.argv[1], directConnection=True, serverSelectionTimeoutMS=1000)
print(c.admin.command("hello").get("secondary") and "SECONDARY" or "")
EOF
)
      [ "$st" = SECONDARY ] && break; sleep 1
    done
    echo "старий $p після start: ${st:-не SECONDARY} за $(( $(ms) - t_st )) мс" | tee -a "$d/mongo.log"
  fi
  wait "$k6_pid"; t_end=$(ms)
  cp results/regions/summary.json results/regions/k6.log "$d/" 2>/dev/null
  sed -n '/^Invariant Checker/,$p' "$d/regions.log" | grep -E '^\s*\[|orders:' > "$d/checker.txt"
  grep -c '\[FAIL' "$d/checker.txt" | sed 's/^/checker FAIL: /'
  # Prometheus за час прогону (крок 5 с)
  for q in 'sum by (dc) (rate(projector_errors_total[30s]))' \
           'histogram_quantile(0.95, sum by (dc, le) (rate(projector_lag_seconds_bucket[30s])))' \
           'sum by (dc, route, code) (rate(http_requests_total{code=~"5.."}[30s]))' \
           'max by (dc, pg_role) (pg_replication_lag_seconds)'; do
    curl -s -G "http://$PROM/api/v1/query_range" --data-urlencode "query=$q" \
      --data-urlencode "start=$((t_start / 1000))" --data-urlencode "end=$((t_end / 1000))" --data-urlencode step=5
    echo
  done > "$d/prom.jsonl"
  .venv/bin/python tools/e6_windows.py "$d" "$MODE" > "$d/windows.md" 2>&1
  head -4 "$d/windows.md" | tail -2
  rm -f "$d/k6.csv.gz"; gzip -f "$d/k6.csv" 2>/dev/null
  [ "$i" -lt "$REPS" ] && sleep "$PAUSE_S"
done
.venv/bin/python tools/e6_windows.py --summary "$OUT" "$MODE" > "$OUT/summary_runs.md" 2>&1
say "готово: $OUT/summary_runs.md"
