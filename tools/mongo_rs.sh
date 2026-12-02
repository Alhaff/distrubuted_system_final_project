#!/bin/sh
# Ручні зміни складу rs0 (S8). Зазвичай члени додає сам healthcheck PRIMARY (infra/mongo/rs_health.js).
#   tools/mongo_rs.sh status                 члени rs0 і їхній стан
#   tools/mongo_rs.sh primary                адреса PRIMARY (як у rs0)
#   tools/mongo_rs.sh add <host:port>        rs.add; адреса = MONGO_ARBITER_ADDR або --arbiter: rs.addArb
#   tools/mongo_rs.sh remove <host:port>     rs.remove; якщо це PRIMARY, спершу rs.stepDown()
# <host:port> як у rs0 (host.containers.internal:27017), тобто HOST_ADDR:MONGO_PORT з .env.
# Члени шукаються за MONGO_RS_MEMBERS з plan.py (INVENTORY, за замовчуванням deploy/inventory.local.yml);
# host.containers.internal з хоста замінюється на LOCAL_HOST (127.0.0.1). mongosh: з хоста, якщо є,
# інакше з образу mongo (--network host).
# Поки адреса є в MONGO_RS_MEMBERS, healthcheck PRIMARY додасть видалений член знову: щоб прибрати його надовго,
# зміни інвентар (plan.py) або підніми ролі mongo з MONGO_RS_AUTO=0.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
INVENTORY=${INVENTORY:-$ROOT/deploy/inventory.local.yml}
LOCAL_HOST=${LOCAL_HOST:-127.0.0.1}
MONGO_IMAGE=${MONGO_IMAGE:-docker.io/library/mongo:8.0}
local_addr() { case "$1" in host.containers.internal:*) echo "$LOCAL_HOST:${1##*:}" ;; *) echo "$1" ;; esac; }
plan_get() { python3 "$ROOT/deploy/plan.py" "$INVENTORY" --get "$1" 2>/dev/null || true; }
MEMBERS=${MONGO_RS_MEMBERS:-$(plan_get MONGO_RS_MEMBERS)}
ARBITER=${MONGO_ARBITER_ADDR:-$(plan_get MONGO_ARBITER_ADDR)}

if command -v mongosh >/dev/null 2>&1; then
  MONGOSH="mongosh"
else
  MONGOSH="podman run --rm -i --network host --entrypoint mongosh $MONGO_IMAGE"
fi
# js <host:port як у rs0> <JS>
js() { $MONGOSH --quiet "mongodb://$(local_addr "$1")/?directConnection=true&serverSelectionTimeoutMS=2000" --eval "$2"; }

primary() {
  for m in $(echo "$MEMBERS" | tr ',' ' '); do
    p=$(js "$m" 'const h = db.hello(); print(h.primary || "")' 2>/dev/null || true)
    [ -n "$p" ] && { echo "$p"; return 0; }
  done
  echo "mongo_rs: PRIMARY не знайдено серед $MEMBERS" >&2
  return 1
}

need_addr() { case "${1:-}" in *:*) ;; *) echo "потрібна адреса host:port (як у rs0)" >&2; exit 2 ;; esac; }

cmd=${1:-status}
case "$cmd" in
  primary) primary ;;
  status)
    p=$(primary)
    js "$p" 'rs.status().members.forEach(m => print(m.name.padEnd(36) + m.stateStr.padEnd(10) +
             (m.optimeDate ? m.optimeDate.toISOString() : "")))' ;;
  add)
    need_addr "${2:-}"; a=$2; p=$(primary)
    if [ "${3:-}" = "--arbiter" ] || [ "$a" = "$ARBITER" ]; then
      js "$p" "db.adminCommand({setDefaultRWConcern: 1, defaultWriteConcern: {w: 'majority'}});
               printjson(rs.addArb('$a').ok)"
    else
      js "$p" "printjson(rs.add({host: '$a'}).ok)"
    fi ;;
  remove)
    need_addr "${2:-}"; a=$2; p=$(primary)
    if [ "$p" = "$a" ]; then
      echo "mongo_rs: $a зараз PRIMARY, rs.stepDown()"
      js "$p" 'try { rs.stepDown(30) } catch (e) { print(e.message) }' || true
      i=0
      while p=$(primary 2>/dev/null) && [ "$p" = "$a" ] || [ -z "${p:-}" ]; do
        i=$((i + 1)); [ "$i" -ge 30 ] && { echo "mongo_rs: новий PRIMARY не обрано" >&2; exit 1; }
        sleep 1
      done
    fi
    js "$p" "printjson(rs.remove('$a').ok)" ;;
  *) echo "використання: $0 status|primary|add <host:port> [--arbiter]|remove <host:port>" >&2; exit 2 ;;
esac
