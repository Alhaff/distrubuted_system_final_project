#!/bin/sh
# Додати worker Citus і перерозподілити шарди (E8, PLAN.md Р2).
#   tools/join_node.sh host.containers.internal:35433
# 1. citus_add_node(host, port): адреса хоста і опублікований порт (contracts/roles.md), не ім'я контейнера;
#    metadata і reference-таблиці копіюються на новий вузол.
# 2. citus_rebalance_start(): фонове завдання переміщення шардів (logical replication, без блокування запису).
# 3. Прогрес з citus_rebalance_status() раз на POLL_S секунд (стани задач і остання помилка задачі,
#    Citus ретраїть задачі сам), до finished / failed / cancelled.
set -eu
. "$(dirname "$0")/citus_lib.sh"
need_node "${1:-}"
POLL_S=${POLL_S:-2}

echo "join_node: до"; placements
id=$(sql "SELECT citus_add_node('$NODE_HOST', $NODE_PORT)")
echo "join_node: citus_add_node $NODE_HOST:$NODE_PORT nodeid=$id"

job=$(sql "SELECT citus_rebalance_start()" 2>&1 | grep -E '^[0-9]+$' || true)
if [ -z "$job" ]; then
  echo "join_node: переміщувати нічого"; placements; exit 0
fi
echo "join_node: rebalance job $job"
t0=$(date +%s)
while :; do
  st=$(sql "SELECT j.state || ' ' || coalesce((SELECT string_agg(k || '=' || n, ' ' ORDER BY k)
                FROM (SELECT t->>'state' AS k, count(*) AS n FROM jsonb_array_elements(j.details->'tasks') t
                       GROUP BY 1) x), '')
              || coalesce('  помилка: ' || (SELECT split_part(t->>'message', E'\n', 1)
                FROM jsonb_array_elements(j.details->'tasks') t WHERE t->>'message' <> '' LIMIT 1), '')
              FROM citus_rebalance_status() j WHERE j.job_id = $job")
  echo "  $(( $(date +%s) - t0 )) с: $st"
  case "$st" in
    finished*) break ;;
    failed*|cancelled*) echo "join_node: rebalance $st" >&2; exit 1 ;;
  esac
  sleep "$POLL_S"
done
echo "join_node: після ($(( $(date +%s) - t0 )) с)"; placements
