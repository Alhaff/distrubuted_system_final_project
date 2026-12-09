#!/usr/bin/env bash
# Додаткові повтори E3 і E4 (до 3 на точку) тими самими параметрами, що й experiments/E3.sh, E4.sh.
#   experiments/E34_reps.sh
set -u
cd "$(dirname "$0")/.."
TRIP=${TRIP:-903}; RATE=${RATE:-150}; RAMP_RATE=${RAMP_RATE:-600}; DURATION=${DURATION:-2m}
OUT=results/E3; . experiments/hold_lib.sh
for b in pg mongo; do
  booking_env INVENTORY_BACKEND="$b"
  for i in 2 3; do
    run_hold "results/E3/$b-all/run$i" TRIP="$TRIP" WAGON=all RATE="$RATE" DURATION="$DURATION"
    run_hold "results/E3/$b-ramp/run$i" TRIP="$TRIP" WAGON=all RATE="$RAMP_RATE" DURATION="$DURATION" RAMP=1
  done
done
.venv/bin/python tools/hold_report.py results/E3 > results/E3/summary_runs.md 2>&1
OUT=results/E4
ctr_limit shard-primary 1 > "$OUT/limits-reps.txt"
for k in trip_id trip_wagon; do
  booking_env INVENTORY_KEY="$k"
  run_hold "results/E4/$k-const/run3" TRIP="$TRIP" WAGON=all RATE="$RATE" DURATION="$DURATION"
  for i in 2 3; do run_hold "results/E4/$k-ramp/run$i" TRIP="$TRIP" WAGON=all RATE="$RAMP_RATE" DURATION="$DURATION" RAMP=1; done
done
ctr_limit shard-primary 2 > /dev/null
booking_env INVENTORY_KEY=trip_id HOLD_TTL_S=600 ADMISSION=on
.venv/bin/python tools/hold_report.py results/E4 > results/E4/summary_runs.md 2>&1
say "готово E3, E4 повтори"
