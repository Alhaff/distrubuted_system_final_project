#!/usr/bin/env bash
# E1: пік і масштабування (PLAN.md розділ 6, GENERATION_PLAN.md E1). Прогноз results/E1/prediction.md.
#   experiments/E1.sh all        усе по черзі (seed, scale, sat, sale у трьох режимах черги)
#   experiments/E1.sh scale|sat|sale <ADMISSION> <QUEUE_MODE>   одна частина в поточному режимі edge
#   experiments/E1.sh edge <ADMISSION> <QUEUE_MODE>              лише перемкнути режим edge
# REP=N: додаткові повтори в каталогах <частина>-<режим>-repN (tools/e1_report.py бере всі).
# scale: regions.js на 1, 2, 3 DC входу (k6 -e DCS) по SCALE_RATES ітерацій/с на DC, черга on.
# sat:   regions.js на всіх DC по SAT_RATES ітерацій/с на DC (вище ADMIT_RATE 100/с), черга on і off.
# sale:  open_sale.js, 3 k6 одночасно (BASE кожного DC, спільний SALE_ID), SALE_RATES на DC, перед кожним
#        прогоном seed --truncate; щосекунди FREE гарячих рейсів через coordinator (free.csv).
# Режим edge (ADMISSION, QUEUE_MODE) змінюється перестворенням nginx і admission на кожній VM через ssh.
# Результат: results/E1/<частина>-<режим>/<точка>, обробка tools/e1_report.py.
# Env: INVENTORY, REMOTE_SSH, SCALE_RATES ("15 30"), SAT_RATES ("50 80"), SALE_RATES ("100 50 25"),
#      SALE_REPS (2), DURATION (2m), SALE_DURATION (90s), PAUSE_S (20), REPO (шлях репо на VM, final_project).
set -u
cd "$(dirname "$0")/.."
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
export REMOTE_SSH=${REMOTE_SSH:-azureuser}
SCALE_RATES=${SCALE_RATES:-15 30}; SAT_RATES=${SAT_RATES:-50 80}; SALE_RATES=${SALE_RATES:-100 50 25}
SALE_REPS=${SALE_REPS:-2}; DURATION=${DURATION:-2m}; SALE_DURATION=${SALE_DURATION:-90s}; PAUSE_S=${PAUSE_S:-20}
REPO=${REPO:-final_project}
. tools/citus_lib.sh
PLAN="python3 deploy/plan.py $INVENTORY"
get() { $PLAN --get "$1" --local; }
key() { echo "$1" | tr a-z- A-Z_; }
say() { echo "[$(date '+%F %T')] $*"; }
DCS_ALL=$(get DCS | tr , ' ')
PROM=$(get "$(key "$($PLAN --role obs | awk '{print $1}')")_PROMETHEUS_ADDR")
PG_ADDR=$(get COORD_ADDR)
HOT=129,229,329,429,529
NSHARDS=$(sql "SELECT count(*) FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0")
primary_of() { sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0 ORDER BY groupid OFFSET $(($1 - 1)) LIMIT 1"; }
host_of() { get "$(key "$1")_HOST"; }

balance() {
  local n want
  for n in $(seq "$NSHARDS"); do
    want=$(plan_get "SHARD_${n}_PRIMARY_ADDR")
    if [ "$(primary_of "$n")" != "$want" ]; then
      say "вирівнювання: шард $n на $want"
      tools/failover.sh "$n" > "results/E1/balance_$n.log" 2>&1 || { say "вирівнювання FAIL"; exit 1; }
    fi
  done
}

edge_mode() {  # edge_mode <on|off> <global|per-dc>
  local dc
  say "edge: ADMISSION=$1 QUEUE_MODE=$2"
  for dc in $DCS_ALL; do
    ssh -o BatchMode=yes "$REMOTE_SSH@$(host_of "$dc")" \
      "cd $REPO && ADMISSION=$1 QUEUE_MODE=$2 make up HOST=$dc INVENTORY=deploy/inventory.yml UP_FLAGS='--no-deps nginx admission'" \
      > "results/E1/edge-$dc.log" 2>&1 &
  done
  wait
  for dc in $DCS_ALL; do
    for _ in $(seq 60); do
      [ "$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://$(get "$(key "$dc")_EDGE_ADDR")/healthz")" = 200 ] && break
      sleep 2
    done
  done
  sleep 5
}

stats_start() {  # CPU контейнерів на VM і k6 на клієнті кожні 5 с
  ( while :; do
      for dc in $DCS_ALL; do
        ssh -o BatchMode=yes -o ConnectTimeout=3 "$REMOTE_SSH@$(host_of "$dc")" \
          "docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}'" 2>/dev/null | sed "s/^/$(date +%s),/" &
      done
      podman stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' 2>/dev/null | grep k6 | sed "s/^/$(date +%s),/" &
      wait; sleep 4
    done ) > "$1/stats.csv" &
  STATS_PID=$!
}
stats_stop() { kill "$STATS_PID" 2>/dev/null; wait "$STATS_PID" 2>/dev/null; }

prom_range() {  # prom_range <файл> <start_s> <end_s>
  local q
  for q in 'sum by (dc) (rate(http_requests_total[30s]))' \
           'sum by (dc, code) (rate(http_requests_total{service="booking"}[30s]))' \
           'max by (dc) (admission_queue_length)' \
           'sum by (dc) (rate(admission_admitted_total[30s]))' \
           'histogram_quantile(0.95, sum by (le, dc) (rate(booking_hold_seconds_bucket[30s])))' \
           'histogram_quantile(0.99, sum by (le, dc) (rate(booking_hold_seconds_bucket[30s])))'; do
    curl -s -G "http://$PROM/api/v1/query_range" --data-urlencode "query=$q" \
      --data-urlencode "start=$2" --data-urlencode "end=$3" --data-urlencode step=5
    echo
  done > "$1"
}

reseed() { make seed INVENTORY="$INVENTORY" SEED_ARGS=--truncate > "$1/seed.log" 2>&1 || say "seed FAIL: $1/seed.log"; }

run_regions() {  # run_regions <каталог> <dcs через кому> <rate> <admission>
  local d=$1 t0 t1
  rm -rf "$d"; mkdir -p "$d"
  say "regions DCS=$2 RATE=$3 ADMISSION=$4"
  stats_start "$d"; t0=$(date +%s)
  make regions LOAD_DC=client RATE="$3" DURATION="$DURATION" FOREIGN_SHARE=0.2 ADMISSION="$4" \
    K6_ARGS="-e DCS=$2 --out csv=fileName=/$d/k6.csv,timeFormat=unix_milli" > "$d/regions.log" 2>&1
  t1=$(date +%s); stats_stop
  cp results/regions/summary.json "$d/" 2>/dev/null
  sed -n '/^Invariant Checker/,$p' "$d/regions.log" > "$d/checker.txt"
  prom_range "$d/prom.jsonl" "$t0" "$t1"
  gzip -f "$d/k6.csv"
  sleep "$PAUSE_S"
}

run_sale() {  # run_sale <каталог> <admission>
  local d=$1 dc i=0 t0 t1 sale rates=($SALE_RATES) pids=()
  rm -rf "$d"; mkdir -p "$d"
  reseed "$d"
  sale="e1-sale-$(date +%s)"
  say "sale $d ADMISSION=$2 RATES=$SALE_RATES sale_id=$sale"
  ( while :; do echo "$(date +%s%3N),$(sql "SELECT count(*) FILTER (WHERE status = 'FREE') || ',' || count(*) FILTER (WHERE status = 'HELD') || ',' || count(*) FILTER (WHERE status = 'SOLD') FROM seat_inventory WHERE trip_id IN ($HOT)" 2>/dev/null)"; sleep 1; done ) > "$d/free.csv" &
  local free_pid=$!
  stats_start "$d"; t0=$(date +%s); echo "$(date +%s%3N)" > "$d/start_ms"
  for dc in $DCS_ALL; do
    BASE="http://$(get "$(key "$dc")_EDGE_ADDR")" RATE="${rates[$i]}" DURATION="$SALE_DURATION" RAMP=10s ADMISSION="$2" \
      SALE_ID="$sale" DC_NAME=client podman-compose -p client --env-file deploy/hosts/client.env -f deploy/roles/load.yml \
      run --rm k6 run --quiet --summary-export="/$d/summary-$dc.json" --console-output="/$d/k6-$dc.log" \
      --tag "dc=$dc" --out "csv=fileName=/$d/k6-$dc.csv,timeFormat=unix_milli" /load/open_sale.js > "$d/open_sale-$dc.log" 2>&1 &
    pids+=($!); i=$((i + 1))
  done
  wait "${pids[@]}"
  t1=$(date +%s); stats_stop; sleep 3; kill "$free_pid" 2>/dev/null; wait "$free_pid" 2>/dev/null
  # checker скидає квитки на кожному RUN_START: один RUN_START (найраніший) на склеєний лог трьох k6
  { grep -ho 'RUN_START [0-9]* trips=[0-9,]*' "$d"/k6-dc-*.log | sort -k2,2n | head -1; grep -hv 'RUN_START' "$d"/k6-dc-*.log; } > "$d/k6-all.log"
  PG_ADDR=$PG_ADDR .venv/bin/python tools/invariant_checker.py --k6-log "$d/k6-all.log" > "$d/checker.txt" 2>&1
  prom_range "$d/prom.jsonl" "$t0" "$t1"
  gzip -f "$d"/k6-dc-*.csv
  sleep "$PAUSE_S"
}

config() {
  {
    echo "date: $(date -Is)"; echo "git: $(git rev-parse HEAD) $(git status --porcelain | wc -l) змінених файлів"
    echo "SCALE_RATES=$SCALE_RATES SAT_RATES=$SAT_RATES SALE_RATES=$SALE_RATES SALE_REPS=$SALE_REPS DURATION=$DURATION SALE_DURATION=$SALE_DURATION"
    echo "DCS: $DCS_ALL; k6 на клієнті ($(hostname), $(nproc) ядер); ADMIT_RATE 100 (edge.yml)"
    echo "розклад: $(for n in $(seq "$NSHARDS"); do printf 'шард %s %s; ' "$n" "$(primary_of "$n")"; done)"
    echo "--- tailscale ping з клієнта"
    for dc in $DCS_ALL; do h=$(host_of "$dc"); echo "$dc $h $(tailscale ping -c 3 "$h" 2>&1 | tail -1)"; done
    echo "--- VM"; for dc in $DCS_ALL; do echo "$dc $(ssh -o BatchMode=yes "$REMOTE_SSH@$(host_of "$dc")" 'echo cpu=$(nproc) $(free -g | awk "/Mem/{print \$2}")G')"; done
  } > results/E1/config.txt 2>&1
}

part() {  # part <scale|sat|sale> <admission> <queue_mode>
  local out=results/E1/$1-$2-$3${REP:+-rep$REP} n rate dcs
  mkdir -p "$out"
  case $1 in
    scale) for rate in $SCALE_RATES; do for n in 1 2 3; do
             dcs=$(echo "$DCS_ALL" | tr ' ' '\n' | head -"$n" | paste -sd,)
             run_regions "$out/dc$n-r$rate" "$dcs" "$rate" "$2"; done; done ;;
    sat)   for rate in $SAT_RATES; do run_regions "$out/dc3-r$rate" "$(echo $DCS_ALL | tr ' ' ,)" "$rate" "$2"; done ;;
    sale)  for i in $(seq "$SALE_REPS"); do run_sale "$out/run$i" "$2"; done ;;
  esac
}

case "${1:-}" in
  all)
    mkdir -p results/E1; balance; config
    say "seed"; mkdir -p results/E1/seed; reseed results/E1/seed
    edge_mode on global
    part scale on global; part sat on global; part sale on global
    edge_mode on per-dc; part sale on per-dc
    edge_mode off global; part sat off global; part sale off global
    edge_mode on global
    .venv/bin/python tools/e1_report.py results/E1 > results/E1/summary_runs.md 2>&1
    say "готово: results/E1/summary_runs.md" ;;
  scale|sat|sale) mkdir -p results/E1; part "$1" "${2:-on}" "${3:-global}" ;;
  edge) edge_mode "${2:-on}" "${3:-global}" ;;
  *) echo "використання: $0 all | scale|sat|sale [on|off] [global|per-dc]" >&2; exit 2 ;;
esac
