#!/usr/bin/env bash
# Додаткові повтори E1: scale і sat другий прогін (REP=2), відкриття продажу третій прогін кожного режиму (REP=3).
#   experiments/E1_reps.sh
set -u
cd "$(dirname "$0")/.."
E=experiments/E1.sh
$E edge on global
REP=2 $E scale on global
REP=2 $E sat on global
REP=3 SALE_REPS=1 $E sale on global
$E edge on per-dc
REP=3 SALE_REPS=1 $E sale on per-dc
$E edge off global
REP=2 $E sat off global
REP=3 SALE_REPS=1 $E sale off global
$E edge on global
.venv/bin/python tools/e1_report.py results/E1 > results/E1/summary_runs.md 2>&1
echo "[$(date '+%F %T')] готово E1 повтори"
