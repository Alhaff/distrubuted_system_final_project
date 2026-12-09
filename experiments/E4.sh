#!/usr/bin/env bash
# E4: ключ шардингу і гарячий рейс (PLAN.md розділ 6, GENERATION_PLAN.md E4). Прогноз results/E4/prediction.md.
#   experiments/E4.sh
# 3 VM Azure (inventory.yml), k6 на клієнті; спершу планувалось на одному хості, перенесено на VM, щоб шарди
# і репліки були на різних машинах. Workers обмежені до 1 CPU (docker update
# --cpus 1 на VM), черга off, HOLD_TTL_S 2. load/hold.js на гарячий рейс TRIP усіма вагонами. INVENTORY_KEY trip_id
# (book_hold, seat_inventory) і trip_wagon (book_hold_tw, seat_inventory_tw): фіксований RATE (CONST_REPS
# повторів) і ramping до RAMP_RATE (пошук насичення). Розподіл: n_tup_upd seat_inventory* на кожному worker.
# Env: TRIP (129), RATE (300), RAMP_RATE (1500), DURATION (2m), CONST_REPS (2), KEYS ("trip_id trip_wagon").
set -u
cd "$(dirname "$0")/.."
OUT=results/E4; mkdir -p "$OUT"
. experiments/hold_lib.sh
TRIP=${TRIP:-129}; RATE=${RATE:-300}; RAMP_RATE=${RAMP_RATE:-1500}; DURATION=${DURATION:-2m}; CONST_REPS=${CONST_REPS:-2}
KEYS=${KEYS:-trip_id trip_wagon}
LIMITS=$(ctr_limit shard-primary 1)
{
  config_common
  echo "TRIP=$TRIP RATE=$RATE RAMP_RATE=$RAMP_RATE DURATION=$DURATION CONST_REPS=$CONST_REPS KEYS=$KEYS HOLD_TTL_S=2 ADMISSION=off"
  echo "ліміт CPU workers: $LIMITS" | tr '\n' ' '; echo
  echo "--- trip_id: шард рейсу $TRIP"
  sql "SELECT s.shardid || ' ' || s.nodename || ':' || s.nodeport FROM citus_shards s WHERE s.shardid = get_shard_id_for_distribution_column('seat_inventory', $TRIP) AND s.table_name::text = 'seat_inventory'"
  echo "--- trip_wagon: вагони рейсу $TRIP за вузлами"
  sql "SELECT s.nodename || ':' || s.nodeport || ' вагонів ' || count(*) || ' шардів ' || count(DISTINCT s.shardid) FROM (SELECT DISTINCT wagon_no FROM seat_inventory WHERE trip_id = $TRIP) w JOIN citus_shards s ON s.shardid = get_shard_id_for_distribution_column('seat_inventory_tw', $TRIP * 32 + w.wagon_no) AND s.table_name::text = 'seat_inventory_tw' GROUP BY s.nodename, s.nodeport ORDER BY 1"
} > "$OUT/config.txt" 2>&1
for k in $KEYS; do
  booking_env INVENTORY_KEY="$k"
  for i in $(seq "$CONST_REPS"); do run_hold "$OUT/$k-const/run$i" TRIP="$TRIP" WAGON=all RATE="$RATE" DURATION="$DURATION"; done
  run_hold "$OUT/$k-ramp/run1" TRIP="$TRIP" WAGON=all RATE="$RAMP_RATE" DURATION="$DURATION" RAMP=1
done
booking_env INVENTORY_KEY=trip_id HOLD_TTL_S=600 ADMISSION=on
ctr_limit shard-primary 2 > /dev/null  # 0 не знімає ліміт; 2 = усі vCPU VM
.venv/bin/python tools/hold_report.py "$OUT" > "$OUT/summary_runs.md" 2>&1
say "готово: $OUT/summary_runs.md"
