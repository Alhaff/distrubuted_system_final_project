# Спільне для experiments/E2.sh, E3.sh і E4.sh (source): 3 VM Azure (inventory.yml), k6 на клієнті,
# навантаження load/hold.js через edge dc-a (trip-aware routing шле hold у DC шарда рейсу).
# booking_env VAR=... : на кожній VM через ssh перестворює booking-api і nginx з цими змінними (ADMISSION=off,
#   HOLD_TTL_S за замовчуванням 2).
# ctr_limit <шаблон імені> <cpus>: docker update --cpus на VM для контейнерів, чиє ім'я містить шаблон (0 = без ліміту).
# run_hold <каталог> KEY=VALUE...: k6 hold.js (summary.json, k6.log, k6.csv.gz), stats.csv (docker stats VM кожні
#   5 с), workers.txt (n_tup_upd seat_inventory* на кожному worker до і після), dups.txt (tools/hold_dups.py).
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
export REMOTE_SSH=${REMOTE_SSH:-azureuser}
. tools/citus_lib.sh
PLAN="python3 deploy/plan.py $INVENTORY"
get() { $PLAN --get "$1" --local; }
key() { echo "$1" | tr a-z- A-Z_; }
say() { echo "[$(date '+%F %T')] $*"; }
DCS_ALL=$(get DCS | tr , ' ')
host_of() { get "$(key "$1")_HOST"; }
BASE=${BASE:-http://$(get DC_A_EDGE_ADDR)}
PAUSE_S=${PAUSE_S:-15}
REPO=${REPO:-final_project}
workers() { sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0 ORDER BY groupid"; }

booking_env() {
  local dc vars
  vars="ADMISSION=off HOLD_TTL_S=${HOLD_TTL_S:-2} $*"
  say "booking-api і nginx: $vars"
  for dc in $DCS_ALL; do
    ssh -o BatchMode=yes "$REMOTE_SSH@$(host_of "$dc")" \
      "cd $REPO && env $vars make up HOST=$dc INVENTORY=deploy/inventory.yml UP_FLAGS='--no-deps booking-api nginx'" \
      > "$OUT/up-$dc.log" 2>&1 &
  done
  wait
  for dc in $DCS_ALL; do
    a=$(get "$(key "$dc")_BOOKING_ADDR")
    for _ in $(seq 60); do [ "$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://$a/healthz")" = 200 ] && break; sleep 2; done
  done
  sleep 5
}

ctr_limit() {
  local dc
  for dc in $DCS_ALL; do
    ssh -o BatchMode=yes "$REMOTE_SSH@$(host_of "$dc")" \
      "for c in \$(docker ps --format '{{.Names}}' | grep -- '$1'); do docker update --cpus $2 \$c >/dev/null && echo \$c cpus=$2; done"
  done
}

upd_counts() {  # рядок "worker n_tup_upd" для seat_inventory і seat_inventory_tw
  local w
  for w in $(workers); do
    echo "$w $(sql_at "$w" "SET citus.override_table_visibility = off; SELECT coalesce(sum(n_tup_upd) FILTER (WHERE relname ~ '^seat_inventory_[0-9]'), 0) || ' ' || coalesce(sum(n_tup_upd) FILTER (WHERE relname ~ '^seat_inventory_tw_[0-9]'), 0) FROM pg_stat_user_tables")"
  done
}

stats_loop() {
  while :; do
    for dc in $DCS_ALL; do
      ssh -o BatchMode=yes -o ConnectTimeout=3 "$REMOTE_SSH@$(host_of "$dc")" \
        "docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}'" 2>/dev/null | sed "s/^/$(date +%s),/" &
    done
    wait; sleep 4
  done
}

run_hold() {  # run_hold <каталог> KEY=VALUE... (TRIP WAGON SEATS RATE DURATION RAMP FORMAT)
  local d=$1; shift
  rm -rf "$d"; mkdir -p "$d"
  say "hold.js $d $*"
  echo "до: $(upd_counts | tr '\n' ';')" > "$d/workers.txt"
  stats_loop > "$d/stats.csv" &
  local sp=$!
  env BASE="$BASE" DC_NAME=client "$@" podman-compose -p client --env-file deploy/hosts/client.env -f deploy/roles/load.yml \
    run --rm $(printf -- '-e %s ' "$@") k6 run --quiet --summary-export="/$d/summary.json" --console-output="/$d/k6.log" \
    --out "csv=fileName=/$d/k6.csv,timeFormat=unix_milli" /load/hold.js > "$d/k6.out" 2>&1
  kill "$sp" 2>/dev/null; wait "$sp" 2>/dev/null
  echo "після: $(upd_counts | tr '\n' ';')" >> "$d/workers.txt"
  .venv/bin/python tools/hold_dups.py "$d/k6.log" > "$d/dups.txt" 2>&1
  gzip -f "$d/k6.csv"
  sleep "$PAUSE_S"
}

config_common() {
  echo "date: $(date -Is)"; echo "git: $(git rev-parse HEAD) $(git status --porcelain | wc -l) змінених файлів"
  echo "3 VM Azure ($(for dc in $DCS_ALL; do printf '%s %s; ' "$dc" "$(host_of "$dc")"; done)), k6 на клієнті $(hostname); BASE=$BASE"
  echo "workers: $(workers | tr '\n' ' ')"
  for w in $(workers); do echo "$w synchronous_standby_names='$(sql_at "$w" 'SHOW synchronous_standby_names')' synchronous_commit=$(sql_at "$w" 'SHOW synchronous_commit') replicas: $(sql_at "$w" "SELECT coalesce(string_agg(application_name || ' ' || sync_state, ', '), '-') FROM pg_stat_replication")"; done
  echo "--- tailscale ping"; for dc in $DCS_ALL; do echo "$dc $(tailscale ping -c 3 "$(host_of "$dc")" 2>&1 | tail -1)"; done
}
