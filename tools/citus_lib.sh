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
export PGCONNECT_TIMEOUT=${PGCONNECT_TIMEOUT:-5}  # недоступний вузол (E7, розділ мережі): не чекати TCP-таймауту
CITUS_IMAGE=${CITUS_IMAGE:-docker.io/citusdata/citus:14.2.0}

if command -v psql >/dev/null 2>&1; then
  PSQL="psql"
else
  PSQL="podman run --rm -i --network host -e PGPASSWORD -e PGCONNECT_TIMEOUT $CITUS_IMAGE psql"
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
# ctr <host:port або host> <аргументи podman>: команда контейнерів на хості адреси. Локальний хост
# (127.0.0.1, host.containers.internal, адреса з hostname -I): podman. Інший хост: ssh REMOTE_SSH@host
# REMOTE_CTR (за замовчуванням docker, як на VM Azure), аргументи екрануються для віддаленої оболонки.
REMOTE_CTR=${REMOTE_CTR:-docker}
is_local_host() {
  case "$1" in 127.0.0.1|localhost|host.containers.internal|"$LOCAL_HOST") return 0 ;; esac
  case " $(hostname -I 2>/dev/null) " in *" $1 "*) return 0 ;; esac
  return 1
}
ctr() {
  h=${1%:*}; shift
  if is_local_host "$h"; then podman "$@"; return; fi
  [ -n "${REMOTE_SSH:-}" ] || { echo "ctr: $h не локальний, задай REMOTE_SSH (користувач ssh, напр. azureuser)" >&2; return 1; }
  q=""; for a in "$@"; do q="$q '$(printf '%s' "$a" | sed "s/'/'\\\\''/g")'"; done
  ssh -o BatchMode=yes -o ConnectTimeout=5 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 "$REMOTE_SSH@$h" "$REMOTE_CTR$q"
}
