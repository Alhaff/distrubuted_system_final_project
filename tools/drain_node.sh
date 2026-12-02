#!/bin/sh
# Вивести worker Citus: перенести всі його шарди на інші вузли і видалити з кластера.
#   tools/drain_node.sh host.containers.internal:35433
# 1. citus_drain_node(host, port): блокуючий виклик, переміщує шарди (logical replication), позначає
#    вузол shouldhaveshards=false. Поки він іде, кожні POLL_S секунд друкуємо get_rebalance_progress().
# 2. citus_remove_node(host, port): вузол без розміщень видаляється з метаданих.
set -eu
. "$(dirname "$0")/citus_lib.sh"
need_node "${1:-}"
POLL_S=${POLL_S:-2}

echo "drain_node: до"; placements
t0=$(date +%s)
sql "SELECT citus_drain_node('$NODE_HOST', $NODE_PORT)" >/dev/null &
pid=$!
while kill -0 "$pid" 2>/dev/null; do
  p=$(sql "SELECT count(*) FILTER (WHERE progress = 2) || ' з ' || count(*) || ' шардів перенесено'
             FROM get_rebalance_progress()" 2>/dev/null || true)
  echo "  $(( $(date +%s) - t0 )) с: ${p:-очікую}"
  sleep "$POLL_S"
done
wait "$pid" || { echo "drain_node: citus_drain_node завершився з помилкою" >&2; exit 1; }
left=$(sql "SELECT count(*) FROM citus_shards s JOIN pg_dist_node n ON n.nodename = s.nodename AND n.nodeport = s.nodeport
             WHERE s.nodename = '$NODE_HOST' AND s.nodeport = $NODE_PORT AND s.citus_table_type = 'distributed'")
[ "$left" = 0 ] || { echo "drain_node: на вузлі лишилось $left шардів" >&2; exit 1; }
sql "SELECT citus_remove_node('$NODE_HOST', $NODE_PORT)" >/dev/null
echo "drain_node: вузол $NODE_HOST:$NODE_PORT видалено ($(( $(date +%s) - t0 )) с)"; placements
