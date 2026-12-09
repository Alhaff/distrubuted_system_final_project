#!/usr/bin/env bash
# E7: що бачать router і Citus під час розділу мережі. Кожні STEP с один рядок на джерело:
#   <час ms> router <dc> last_ok_age=<с> <dc>=<рейсів> ...
#   <час ms> pg <coord|worker-dc-a> <groupid>=<host:port> ...
# Запуск з кореня репозиторію (citus_lib.sh), паралельно з experiments/E7.sh:
#   tools/e7_probe.sh <файл> <тривалість, с> [STEP]
set -u
cd "$(dirname "$0")/.."
OUTF=$1; DUR=$2; STEP=${3:-5}
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
. tools/citus_lib.sh
get() { python3 deploy/plan.py "$INVENTORY" --get "$1" 2>/dev/null; }
RA=$(get DC_A_ROUTER_ADDR); RC=$(get DC_C_ROUTER_ADDR); WA=$(get DC_A_PG_SHARD_PRIMARY_ADDR)
ms() { date +%s%3N; }
NODES="SELECT string_agg(groupid || '=' || nodename || ':' || nodeport, ' ' ORDER BY groupid) FROM pg_dist_node WHERE noderole = 'primary'"
ROUTES_PY='
import json, sys, time
d = json.load(sys.stdin); c = {}
for v in d.get("routes", {}).values(): c[v] = c.get(v, 0) + 1
print("last_ok_age=%.0f" % (time.time() - (d.get("last_ok") or 0)), " ".join("%s=%d" % kv for kv in sorted(c.items())))'
export -f sql sql_at local_addr
export PSQL COORD PG_USER PG_DB LOCAL_HOST NODES
end=$(( $(date +%s) + DUR ))
while [ "$(date +%s)" -lt "$end" ]; do
  t=$(ms)
  for r in "dc-a $RA" "dc-c $RC"; do
    dc=${r% *}; addr=${r#* }
    line=$(curl -s -m 3 "http://$addr/routes" | python3 -c "$ROUTES_PY" 2>&1)
    echo "$t router $dc ${line:-FAIL}" >> "$OUTF"
  done
  ( echo "$t pg coord $(timeout 6 bash -c 'sql "$NODES"' 2>&1 | tr '\n' ' ')" >> "$OUTF" ) &
  ( export WA; echo "$t pg worker-dc-a $(timeout 6 bash -c 'sql_at "$WA" "$NODES"' 2>&1 | tr '\n' ' ')" >> "$OUTF" ) &
  sleep "$STEP"
done
wait
