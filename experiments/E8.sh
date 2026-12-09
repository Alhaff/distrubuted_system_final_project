#!/usr/bin/env bash
# E8: масштабування без зупинки (PLAN.md розділ 6, GENERATION_PLAN.md E8). Прогноз results/E8/prediction.md.
#   experiments/E8.sh
# Під навантаженням regions.js (3 DC, RATE на DC, нижче насичення) на VM NEW_DC піднімається новий worker
# Citus (роль shard-primary у проєкті цього DC, порт PG_SHARD_PRIMARY_PORT з його .env), tools/join_node.sh
# додає його і запускає rebalance, після паузи tools/drain_node.sh виводить вузол назад. Потім k6 зупиняється,
# контейнер і том worker видаляються. Mongo не змінюється (rs0 уже з 3 членів, по одному на DC).
# Позначки часу (ms) у events.txt, обробка tools/e8_windows.py: p99 hold і помилки до, під час join,
# між, під час drain, після; RPS рейсів за DC з router до і після.
# Env: INVENTORY, REMOTE_SSH, REPS (3), RATE (15), NEW_DC (dc-c), WARM_S (60), HOLD_S (60), PAUSE_S (30),
#      REPO (final_project), START (1: дозапуск повторів START..REPS, config-from<START>.txt).
set -u
cd "$(dirname "$0")/.."
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
export REMOTE_SSH=${REMOTE_SSH:-azureuser}
REPS=${REPS:-3}; RATE=${RATE:-15}; NEW_DC=${NEW_DC:-dc-c}; WARM_S=${WARM_S:-60}; HOLD_S=${HOLD_S:-60}
PAUSE_S=${PAUSE_S:-30}; REPO=${REPO:-final_project}
. tools/citus_lib.sh
PLAN="python3 deploy/plan.py $INVENTORY"
get() { $PLAN --get "$1" --local; }
key() { echo "$1" | tr a-z- A-Z_; }
say() { echo "[$(date '+%F %T')] $*"; }
ms() { date +%s%3N; }
pg_up() { a=$(local_addr "$1"); $PSQL -h "${a%:*}" -p "${a##*:}" -U "$PG_USER" -d "$PG_DB" -qAtX -c 'SELECT 1' >/dev/null 2>&1; }
NEW_HOST=$(get "$(key "$NEW_DC")_HOST")
NEW_PORT=$(grep '^PG_SHARD_PRIMARY_PORT=' "deploy/hosts/$NEW_DC.env" | cut -d= -f2)
NODE=$NEW_HOST:$NEW_PORT
ROUTER=$(get "$(key "$(get DCS | cut -d, -f1)")_ROUTER_ADDR")
PG_ADDR=$(get COORD_ADDR)
OUT=results/E8; mkdir -p "$OUT"
VM="ssh -o BatchMode=yes $REMOTE_SSH@$NEW_HOST"
WCOMPOSE="cd $REPO && PATH=\$PWD/deploy/docker/bin:\$PATH podman-compose -p $NEW_DC --env-file deploy/hosts/$NEW_DC.env -f deploy/roles/shard-primary.yml"

routes() { curl -s "http://$ROUTER/routes" | python3 -c 'import json,sys,collections; r=json.load(sys.stdin)["routes"]; print(dict(sorted(collections.Counter(r.values()).items())))'; }
worker_up() {
  $VM "$WCOMPOSE up -d shard-primary" > "$1/worker_up.log" 2>&1
  for _ in $(seq 60); do pg_up "$NODE" && return 0; sleep 2; done
  say "worker $NODE не піднявся"; return 1
}
worker_rm() {
  $VM "$WCOMPOSE rm -sfv shard-primary; docker volume rm -f ${NEW_DC}_shardprimarydata" > "$1/worker_rm.log" 2>&1
}

{
  echo "date: $(date -Is)"; echo "git: $(git rev-parse HEAD) $(git status --porcelain | wc -l) змінених файлів"
  echo "REPS=$REPS RATE=$RATE/DC NEW_DC=$NEW_DC NODE=$NODE WARM_S=$WARM_S HOLD_S=$HOLD_S; reset і seed не виконувались"
  echo "pg_dist_node: $(sql "SELECT string_agg(groupid || '=' || nodename || ':' || nodeport || ' ' || noderole, ', ' ORDER BY groupid, noderole) FROM pg_dist_node")"
  echo "розміщення:"; placements
  echo "routes: $(routes)"
  echo "--- tailscale ping"; for dc in $(get DCS | tr , ' '); do h=$(get "$(key "$dc")_HOST"); echo "$dc $(tailscale ping -c 3 "$h" 2>&1 | tail -1)"; done
} > "$OUT/config${START:+-from$START}.txt" 2>&1

for i in $(seq "${START:-1}" "$REPS"); do
  d=$OUT/run$i; rm -rf "$d"; mkdir -p "$d"
  say "повтор $i: worker $NODE"
  worker_rm "$d"; worker_up "$d" || exit 1
  : > "$d/events.txt"
  make regions LOAD_DC=client RATE="$RATE" DURATION=20m FOREIGN_SHARE=0.2 \
    K6_ARGS="--out csv=fileName=/$d/k6.csv,timeFormat=unix_milli" > "$d/regions.log" 2>&1 &
  k6_pid=$!
  echo "k6_start $(ms)" >> "$d/events.txt"
  sleep "$WARM_S"
  echo "routes_before $(routes)" >> "$d/events.txt"
  echo "join_start $(ms)" >> "$d/events.txt"
  tools/join_node.sh "$NODE" > "$d/join.log" 2>&1; echo "join_rc $?" >> "$d/events.txt"
  echo "join_end $(ms)" >> "$d/events.txt"
  sleep 10; echo "routes_joined $(routes)" >> "$d/events.txt"
  sleep "$((HOLD_S - 10))"
  echo "drain_start $(ms)" >> "$d/events.txt"
  tools/drain_node.sh "$NODE" > "$d/drain.log" 2>&1; echo "drain_rc $?" >> "$d/events.txt"
  echo "drain_end $(ms)" >> "$d/events.txt"
  sleep 10; echo "routes_after $(routes)" >> "$d/events.txt"
  sleep "$((HOLD_S - 10))"
  echo "k6_stop $(ms)" >> "$d/events.txt"
  podman ps -q --filter name=client_k6 | xargs -r podman stop -t 15 > /dev/null
  wait "$k6_pid"
  sed -n '/^Invariant Checker/,$p' "$d/regions.log" > "$d/checker.txt"
  cp results/regions/summary.json "$d/" 2>/dev/null
  gzip -f "$d/k6.csv"
  worker_rm "$d"
  # Відкладене прибирання старих розміщень на видаленому worker уже неможливе: такі записи pg_dist_cleanup
  # блокують наступний перенос тих самих шардів (повтор 3: rebalance 607 с замість 155 с). Видаляємо їх.
  sql "DELETE FROM pg_dist_cleanup WHERE node_group_id NOT IN (SELECT groupid FROM pg_dist_node) RETURNING record_id" \
    > "$d/cleanup_removed.txt" 2>&1
  .venv/bin/python tools/e8_windows.py "$d" > "$d/windows.md" 2>&1
  say "повтор $i: $(grep -E '^(join|drain)_rc' "$d/events.txt" | tr '\n' ' ')"
  sleep "$PAUSE_S"
done
.venv/bin/python tools/e8_windows.py --summary "$OUT" > "$OUT/summary_runs.md" 2>&1
say "готово: $OUT/summary_runs.md"
