#!/usr/bin/env bash
# E2: JSON проти Protobuf (PLAN.md розділ 6, GENERATION_PLAN.md E2). Прогноз results/E2/prediction.md.
#   experiments/E2.sh
# 3 VM Azure (inventory.yml, k6 на клієнті; план був один хост, перенесено на VM: шарди і репліки на різних машинах), черга off, HOLD_TTL_S 2. Booking API кожного DC
# обмежено до 1 CPU (docker update --cpus 1 на VM). load/hold.js на рейс TRIP усіма вагонами, FORMAT json і proto:
# фіксований RATE (CONST_REPS) і ramping до RAMP_RATE. Розмір тіл: метрики k6 hold_req_body_bytes і
# hold_resp_body_bytes, повний обмін: data_sent і data_received на запит.
# Скорочення методики: лише hold, оплата не міряється (Payment Mock не потрібен).
# Env: TRIP (129), RATE (300), RAMP_RATE (1500), DURATION (2m), CONST_REPS (2).
set -u
cd "$(dirname "$0")/.."
OUT=results/E2; mkdir -p "$OUT"
. experiments/hold_lib.sh
TRIP=${TRIP:-129}; RATE=${RATE:-300}; RAMP_RATE=${RAMP_RATE:-1500}; DURATION=${DURATION:-2m}; CONST_REPS=${CONST_REPS:-2}
booking_env
LIMITS=$(ctr_limit booking-api 1)
{
  config_common
  echo "TRIP=$TRIP RATE=$RATE RAMP_RATE=$RAMP_RATE DURATION=$DURATION CONST_REPS=$CONST_REPS HOLD_TTL_S=2 ADMISSION=off"
  echo "ліміт CPU Booking API: $LIMITS" | tr '\n' ' '; echo
} > "$OUT/config.txt" 2>&1
for f in json proto; do
  for i in $(seq "$CONST_REPS"); do run_hold "$OUT/$f-const/run$i" TRIP="$TRIP" WAGON=all RATE="$RATE" DURATION="$DURATION" FORMAT="$f"; done
  run_hold "$OUT/$f-ramp/run1" TRIP="$TRIP" WAGON=all RATE="$RAMP_RATE" DURATION="$DURATION" RAMP=1 FORMAT="$f"
done
booking_env HOLD_TTL_S=600 ADMISSION=on
.venv/bin/python tools/hold_report.py "$OUT" > "$OUT/summary_runs.md" 2>&1
for d in "$OUT"/*/run*; do
  python3 -c 'import json,sys; m=json.load(open(sys.argv[1]))["metrics"]; n=m["http_reqs"]["count"]; f=lambda k: m.get(k,{}).get("avg"); print(sys.argv[2], "req_body", f("hold_req_body_bytes"), "resp_body", f("hold_resp_body_bytes"), "sent/req", round(m["data_sent"]["count"]/n), "recv/req", round(m["data_received"]["count"]/n))' "$d/summary.json" "$d"
done >> "$OUT/summary_runs.md" 2>&1
say "готово: $OUT/summary_runs.md"
