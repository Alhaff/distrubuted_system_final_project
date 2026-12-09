#!/usr/bin/env bash
# E5: ціна синхронної реплікації між DC (PLAN.md розділ 6, GENERATION_PLAN.md E5).
#   experiments/E5.sh latency   sync on/off x FOREIGN_SHARE 0/1, по LAT_REPS прогонів regions.js
#   experiments/E5.sh loss      sync on/off, по LOSS_REPS повторів E6.sh pg з SIGKILL primary
# Перед кожною частиною розклад вирівнюється: primary кожного шарда на SHARD_<n>_PRIMARY_ADDR з plan.py
# (шард 1 dc-a, шард 2 dc-b), плановим tools/failover.sh.
# latency: результат results/E5/latency/sync-<on|off>-fs<0|1>/runN (k6.csv.gz, summary.json, prom.json),
#   обробка tools/e5_latency.py. Застарілі читання: проекція в Mongo оновлюється з Kafka, тож вікно
#   застарілого стану схеми вагона = projector_lag_seconds (p50, p95 з Prometheus за прогін).
# loss: results/E5/loss-<on|off>/runN, формат E6 (kill_ms, failover.log, checker.txt, windows.json).
# Env: INVENTORY, REMOTE_SSH, LOAD_DC, RATE (5), LAT_REPS (3), LAT_DURATION (2m), LOSS_REPS (10),
#      LOSS_DURATION (2m30s), KILL_AT (60), PAUSE_S (20), MODES ("on off").
set -u
PART=${1:-}
case "$PART" in latency|loss) ;; *) echo "використання: $0 latency|loss" >&2; exit 2 ;; esac
cd "$(dirname "$0")/.."
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
export REMOTE_SSH=${REMOTE_SSH:-azureuser}
export LOAD_DC=${LOAD_DC:-client}
RATE=${RATE:-5}; LAT_REPS=${LAT_REPS:-3}; LAT_DURATION=${LAT_DURATION:-2m}; LOSS_REPS=${LOSS_REPS:-10}
LOSS_DURATION=${LOSS_DURATION:-2m30s}; KILL_AT=${KILL_AT:-60}; PAUSE_S=${PAUSE_S:-20}; MODES=${MODES:-on off}
. tools/citus_lib.sh
PLAN="python3 deploy/plan.py $INVENTORY"
get() { $PLAN --get "$1" --local; }
key() { echo "$1" | tr a-z- A-Z_; }
say() { echo "[$(date '+%F %T')] $*"; }
PROM=$(get "$(key "$($PLAN --role obs | awk '{print $1}')")_PROMETHEUS_ADDR")
NSHARDS=$(sql "SELECT count(*) FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0")
primary_of() { sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0 ORDER BY groupid OFFSET $(($1 - 1)) LIMIT 1"; }

balance() {
  local n want
  for n in $(seq "$NSHARDS"); do
    want=$(plan_get "SHARD_${n}_PRIMARY_ADDR")
    if [ "$(primary_of "$n")" != "$want" ]; then
      say "вирівнювання: шард $n на $want"
      tools/failover.sh "$n" > "$1/balance_$n.log" 2>&1 || { say "вирівнювання FAIL: $1/balance_$n.log"; exit 1; }
    fi
  done
}
layout() { local n; for n in $(seq "$NSHARDS"); do printf 'шард %s primary %s; ' "$n" "$(primary_of "$n")"; done; echo; }

prom_range() {  # prom_range <файл> <start_s> <end_s>
  for q in 'histogram_quantile(0.5, sum by (le) (rate(projector_lag_seconds_bucket[1m])))' \
           'histogram_quantile(0.95, sum by (le) (rate(projector_lag_seconds_bucket[1m])))' \
           'histogram_quantile(0.5, sum by (le) (rate(booking_confirm_seconds_bucket[1m])))' \
           'histogram_quantile(0.99, sum by (le) (rate(booking_confirm_seconds_bucket[1m])))' \
           'max(pg_replication_lag_seconds)'; do
    curl -s -G "http://$PROM/api/v1/query_range" --data-urlencode "query=$q" \
      --data-urlencode "start=$2" --data-urlencode "end=$3" --data-urlencode step=5
    echo
  done > "$1"
}

if [ "$PART" = latency ]; then
  OUT=results/E5/latency; mkdir -p "$OUT"
  balance "$OUT"
  {
    echo "date: $(date -Is)"; echo "git: $(git rev-parse HEAD) $(git status --porcelain | wc -l) змінених файлів"
    echo "RATE=$RATE/DC LAT_REPS=$LAT_REPS LAT_DURATION=$LAT_DURATION MODES=$MODES; reset і seed не виконувались"
    echo "розклад: $(layout)"
    echo "--- tailscale ping з клієнта"
    for h in $(python3 -c 'import sys, yaml; print(*[d["host"] for d in yaml.safe_load(open(sys.argv[1]))["dcs"] if d.get("db", True)])' "$INVENTORY"); do
      echo "$h $(tailscale ping -c 3 "$h" 2>&1 | tail -1)"; done
  } > "$OUT/config.txt" 2>&1
  for s in $MODES; do
    tools/set_sync.sh "$s" > "$OUT/sync-$s.log" 2>&1
    for fs in 0 1; do
      for i in $(seq "$LAT_REPS"); do
        d=$OUT/sync-$s-fs$fs/run$i; rm -rf "$d"; mkdir -p "$d"
        say "latency sync=$s FOREIGN_SHARE=$fs повтор $i"
        t0=$(date +%s)
        make regions RATE="$RATE" DURATION="$LAT_DURATION" FOREIGN_SHARE="$fs" \
          K6_ARGS="--out csv=fileName=/$d/k6.csv,timeFormat=unix_milli" > "$d/regions.log" 2>&1
        t1=$(date +%s)
        cp results/regions/summary.json "$d/" 2>/dev/null
        sed -n '/^Invariant Checker/,$p' "$d/regions.log" | grep -E '^\s*\[|orders:' > "$d/checker.txt"
        prom_range "$d/prom.jsonl" "$((t0 + 30))" "$t1"
        gzip -f "$d/k6.csv"
        sleep "$PAUSE_S"
      done
    done
  done
  tools/set_sync.sh on > "$OUT/sync-on-final.log" 2>&1
  .venv/bin/python tools/e5_latency.py "$OUT" > "$OUT/summary_runs.md" 2>&1
  say "готово: $OUT/summary_runs.md"
else
  for s in $MODES; do
    OUT=results/E5/loss-$s; mkdir -p "$OUT"
    balance "$OUT"
    tools/set_sync.sh "$s" > "$OUT/sync.log" 2>&1
    say "loss sync=$s: $LOSS_REPS повторів, SIGKILL primary шарда 1"
    OUT=$OUT REPS=$LOSS_REPS DURATION=$LOSS_DURATION KILL_AT=$KILL_AT PAUSE_S=$PAUSE_S KILL_CMD=kill \
      experiments/E6.sh pg > "$OUT/run.log" 2>&1
    say "loss sync=$s: $(grep -c . "$OUT/summary_runs.md" 2>/dev/null) рядків зведення"
  done
  tools/set_sync.sh on > results/E5/sync-on-final.log 2>&1
fi
