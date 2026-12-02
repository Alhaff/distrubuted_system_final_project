# Спільне для tools/join_node.sh, drain_node.sh, set_sync.sh, failover.sh (source).
# COORD: coordinator з хоста; за замовчуванням COORD_ADDR з plan.py (INVENTORY, за замовчуванням
# deploy/inventory.local.yml), де host.containers.internal замінено на 127.0.0.1 (LOCAL_HOST).
# psql: з хоста, якщо є, інакше з образу Citus (--network host, бачить опубліковані порти).
ROOT=$(cd "$(dirname "$0")/.." && pwd)
INVENTORY=${INVENTORY:-$ROOT/deploy/inventory.local.yml}
LOCAL_HOST=${LOCAL_HOST:-127.0.0.1}
# адреса з метаданих (host.containers.internal:25433) -> адреса, за якою її бачить цей хост
local_addr() { case "$1" in host.containers.internal:*) echo "$LOCAL_HOST:${1##*:}" ;; *) echo "$1" ;; esac; }
plan_get() { python3 "$ROOT/deploy/plan.py" "$INVENTORY" --get "$1"; }
COORD=${COORD:-$(local_addr "$(plan_get COORD_ADDR)")}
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
# sql_at <host:port як у метаданих> <SQL>
sql_at() { a=$(local_addr "$1"); $PSQL -v ON_ERROR_STOP=1 -h "${a%:*}" -p "${a##*:}" -U "$PG_USER" -d "$PG_DB" -qAtX -c "$2"; }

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
