#!/usr/bin/env bash
# Контрольний прогін M2 (S11): make reset, make seed, regions.js DURATION (15m) на всі DC, checker,
# перевірка рестартів контейнерів, середні RPS за DC з Prometheus і посилання на дашборд Grafana з
# часовим діапазоном прогону. Усе в results/M2/ (run.log, reset.log, seed.log, regions.log, summary.md,
# summary.json k6). Запуск у фоні: make run15 (RUN15_FG=1 на передньому плані).
# Env: DURATION (15m), RATE (5 ітерацій/с на кожен DC), FOREIGN_SHARE (0.2), SKIP_RESET=1 (без reset і seed).
# S12 (M3): INVENTORY=deploy/inventory.yml OUT=results/M3. Reset з таким інвентарем (down -v, make up кожного DC,
# make bootstrap-multi) лише коли всі DC на цьому хості; на кількох ноутбуках SKIP_RESET=1 після спільного up.
set -uo pipefail
cd "$(dirname "$0")/.."
OUT=${OUT:-results/M2}
DURATION=${DURATION:-15m}
RATE=${RATE:-5}
FOREIGN_SHARE=${FOREIGN_SHARE:-0.2}
INV=${INVENTORY:-deploy/inventory.local.yml}
export INVENTORY=$INV
PLAN="python3 deploy/plan.py $INV"
mkdir -p "$OUT"
ts() { date '+%F %T'; }
say() { echo "[$(ts)] $*"; }

restarts() {  # name=RestartCount усіх контейнерів dc-*
  podman ps -aq --filter 'name=^dc-' | xargs -r podman inspect --format '{{.Name}}={{.RestartCount}}' | sort
}

if [ "${SKIP_RESET:-0}" != 1 ]; then
  if [ "$INV" = deploy/inventory.local.yml ]; then
    say "make reset"
    make reset > "$OUT/reset.log" 2>&1 || { say "reset FAIL, див. $OUT/reset.log"; exit 1; }
  else
    my=" $(hostname -I) "
    for h in $(python3 -c 'import sys, yaml; print(*{d["host"] for d in yaml.safe_load(open(sys.argv[1]))["dcs"]})' "$INV"); do
      [[ "$my" == *" $h "* ]] || { say "DC на іншому хості ($h): reset лише вручну, запусти з SKIP_RESET=1"; exit 1; }
    done
    say "reset: down -v, make up кожного DC, bootstrap-multi ($INV)"
    { make down-v && for dc in $($PLAN --list); do make up HOST="$dc" || exit 1; done && make bootstrap-multi; } \
      > "$OUT/reset.log" 2>&1 || { say "reset FAIL, див. $OUT/reset.log"; exit 1; }
  fi
  say "make seed"
  make seed > "$OUT/seed.log" 2>&1 || { say "seed FAIL, див. $OUT/seed.log"; exit 1; }
  grep -iE 'с$|seconds|разом|total' "$OUT/seed.log" | tail -3
fi

# Після seed усі контейнери мають бути healthy; базова лінія рестартів
for _ in $(seq 60); do
  bad=$(podman ps --filter 'name=^dc-' --format '{{.Names}} {{.Status}}' | grep -E 'starting|unhealthy|Restarting' || true)
  [ -z "$bad" ] && break; sleep 5
done
[ -n "$bad" ] && say "не healthy після 5 хв: $bad"
restarts > "$OUT/restarts.before"

obs=$($PLAN --role obs | awk '{print $1}')
key=$(echo "$obs" | tr a-z- A-Z_)
GRAFANA=$($PLAN --get "${key}_GRAFANA_ADDR" --local)
PROM=$($PLAN --get "${key}_PROMETHEUS_ADDR" --local)
DCS=$($PLAN --role edge | tr ' ' ,)  # DC з edge (без клієнта db: false)

say "regions.js: DCS=$DCS RATE=$RATE/DC DURATION=$DURATION FOREIGN_SHARE=$FOREIGN_SHARE"
from=$(date +%s%3N)
make regions RATE="$RATE" DURATION="$DURATION" FOREIGN_SHARE="$FOREIGN_SHARE" > "$OUT/regions.log" 2>&1
rc=$?
to=$(date +%s%3N)
cp results/regions/summary.json "$OUT/summary.json" 2>/dev/null
say "regions rc=$rc ($(( (to - from) / 1000 )) с)"

# Рестарти і стан контейнерів після прогону
restarts > "$OUT/restarts.after"
restarted=$(diff "$OUT/restarts.before" "$OUT/restarts.after" | grep '^>' | sed 's/^> //' || true)
# unhealthy одразу після прогону буває через перевантаження хоста (healthcheck exec з таймаутом):
# фіксуємо обидва моменти, одразу і після очікування до 2 хв
unhealthy_end=$(podman ps -a --filter 'name=^dc-' --format '{{.Names}}' --filter health=unhealthy | paste -sd' ')
for _ in $(seq 24); do
  restarting=$(podman ps -a --filter 'name=^dc-' --format '{{.Names}} {{.Status}}' | grep -E 'Restarting|unhealthy' || true)
  [ -z "$restarting" ] && break; sleep 5
done
exited=$(podman ps -a --filter 'name=^dc-' --filter status=exited --format '{{.Names}}' | grep -v -- '-init_' || true)

checker=$(sed -n '/^Invariant Checker/,$p' "$OUT/regions.log" | grep -vE '^\s+[a-z_]+=' | head -30)

# Середній RPS за DC за прогін (Prometheus, сервіси edge)
win=$(( (to - from) / 1000 ))
q="avg_over_time((sum by (dc) (rate(http_requests_total{job=~\"booking|search|admission\"}[1m])))[${win}s:15s])"
for _ in 1 2 3 4 5; do
rps=$(curl -s -m 20 --get "http://$PROM/api/v1/query" --data-urlencode "query=$q" --data-urlencode "time=$(( to / 1000 ))" |
  python3 -c 'import json, sys
for r in sorted(json.load(sys.stdin)["data"]["result"], key=lambda r: r["metric"].get("dc", "")):
    print("| %s | %.1f |" % (r["metric"].get("dc"), float(r["value"][1])))' 2>/dev/null)
[ -n "$rps" ] && break; sleep 10
done

link="http://$GRAFANA/d/uz-main/uz-booking?from=$from&to=$to"
{
  echo "# ${OUT##*/}: $DURATION regions.js на $DCS, інвентар $INV"
  echo
  echo "- час: $(date -d "@$(( from / 1000 ))" '+%F %T') - $(date -d "@$(( to / 1000 ))" '+%T'), $win с"
  echo "- параметри: RATE=$RATE ітерацій/с на DC, FOREIGN_SHARE=$FOREIGN_SHARE, k6 rc=$rc"
  echo "- дашборд: $link"
  echo "- рестарти за прогін: ${restarted:-немає}"
  echo "- unhealthy одразу після k6: ${unhealthy_end:-немає}"
  echo "- restarting / unhealthy через 2 хв: $(echo ${restarting:-немає}); exited: ${exited:-немає}"
  echo
  echo "## Середній RPS за DC (Booking, Search, Admission)"
  echo
  echo "| DC | RPS |"
  echo "|---|---|"
  echo "${rps:-| (Prometheus не відповів) | |}"
  echo
  echo "## Invariant Checker"
  echo
  echo '```'
  echo "$checker"
  echo '```'
  echo
  echo "## k6"
  echo
  echo '```'
  sed 's/\x1b\[[0-9;]*[A-Za-z]//g' "$OUT/regions.log" | sed -n '/THRESHOLDS/,$p' | grep -vE '^\s*$|max>=0' | head -60
  echo '```'
} > "$OUT/summary.md"
say "готово: $OUT/summary.md"
say "дашборд: $link"
