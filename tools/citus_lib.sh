# Спільне для tools/join_node.sh і tools/drain_node.sh (source).
# COORD: coordinator з хоста, за замовчуванням 127.0.0.1:15432 (опублікований порт dc-a).
# psql: з хоста, якщо є, інакше з образу Citus (--network host, бачить опубліковані порти).
COORD=${COORD:-127.0.0.1:15432}
PG_USER=${PG_USER:-uz}
PG_DB=${PG_DB:-uz}
export PGPASSWORD=${PG_PASSWORD:-uz}
CITUS_IMAGE=${CITUS_IMAGE:-docker.io/citusdata/citus:14.2.0}

if command -v psql >/dev/null 2>&1; then
  PSQL="psql"
else
  PSQL="podman run --rm -i --network host -e PGPASSWORD $CITUS_IMAGE psql"
fi

sql() { $PSQL -v ON_ERROR_STOP=1 -h "${COORD%:*}" -p "${COORD##*:}" -U "$PG_USER" -d "$PG_DB" -qAtX -c "$1"; }

need_node() {
  case "${1:-}" in
    *:*) NODE_HOST=${1%:*}; NODE_PORT=${1##*:} ;;
    *) echo "використання: $0 <host:port> (адреса, яку бачить coordinator, як у pg_dist_node)" >&2; exit 2 ;;
  esac
}

placements() {
  sql "SELECT nodename || ':' || nodeport || '  shards=' || count(*) || '  ' || pg_size_pretty(sum(shard_size))
         FROM citus_shards GROUP BY nodename, nodeport ORDER BY nodeport"
}
