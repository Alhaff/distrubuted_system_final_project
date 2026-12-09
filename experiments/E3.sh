#!/usr/bin/env bash
# E3: PostgreSQL проти MongoDB для інвентаря (PLAN.md розділ 6, GENERATION_PLAN.md E3). Прогноз results/E3/prediction.md.
#   experiments/E3.sh
# 3 VM Azure (inventory.yml, k6 на клієнті; план був один хост, перенесено на VM: шарди і репліки на різних машинах), черга off, HOLD_TTL_S 2. load/hold.js на гарячий
# рейс TRIP: один гарячий вагон HOT_WAGON (максимальна конкуренція) і рівномірно по вагонах (all).
# INVENTORY_BACKEND pg (book_hold у Citus, sync standby) і mongo (wagon_inventory, findOneAndUpdate, writeConcern
# majority на rs0). Фіксований RATE і ramping до RAMP_RATE для all. Дублі: tools/hold_dups.py за логом k6.
# Env: TRIP (129), HOT_WAGON (1), RATE (300), RAMP_RATE (1500), DURATION (2m), BACKENDS ("pg mongo").
set -u
cd "$(dirname "$0")/.."
OUT=results/E3; mkdir -p "$OUT"
. experiments/hold_lib.sh
TRIP=${TRIP:-129}; HOT_WAGON=${HOT_WAGON:-1}; RATE=${RATE:-300}; RAMP_RATE=${RAMP_RATE:-1500}; DURATION=${DURATION:-2m}
BACKENDS=${BACKENDS:-pg mongo}
{
  config_common
  echo "TRIP=$TRIP HOT_WAGON=$HOT_WAGON RATE=$RATE RAMP_RATE=$RAMP_RATE DURATION=$DURATION BACKENDS=$BACKENDS HOLD_TTL_S=2 ADMISSION=off"
  echo "Mongo: writeConcern majority (services/booking_api/app/inventory.py), rs0: $(INVENTORY=$INVENTORY tools/mongo_rs.sh status 2>&1 | tr -s ' ' | tr '\n' ';')"
} > "$OUT/config.txt" 2>&1
for b in $BACKENDS; do
  booking_env INVENTORY_BACKEND="$b"
  run_hold "$OUT/$b-hot/run1" TRIP="$TRIP" WAGON="$HOT_WAGON" RATE="$RATE" DURATION="$DURATION"
  run_hold "$OUT/$b-all/run1" TRIP="$TRIP" WAGON=all RATE="$RATE" DURATION="$DURATION"
  run_hold "$OUT/$b-ramp/run1" TRIP="$TRIP" WAGON=all RATE="$RAMP_RATE" DURATION="$DURATION" RAMP=1
done
booking_env INVENTORY_BACKEND=pg HOLD_TTL_S=600 ADMISSION=on
.venv/bin/python tools/hold_report.py "$OUT" > "$OUT/summary_runs.md" 2>&1
say "готово: $OUT/summary_runs.md"
