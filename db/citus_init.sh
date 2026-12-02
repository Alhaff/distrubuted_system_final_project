#!/bin/sh
# Ініціалізація кластера Citus (роль coord, контейнер coord-init). Ідемпотентно.
#  1. чекає coordinator і workers з SHARD_<N>_PRIMARY_ADDR (адреси хоста з .env);
#  2. citus_set_coordinator_host(COORD_ADDR), citus_add_node для кожного worker-а
#     (пароль між вузлами дає ~/.pgpass з db/citus_entrypoint.sh);
#  3. contracts/schema.sql, якщо таблиць ще немає (розподіл таблиць у його DO-блоці);
#  4. db/booking_functions.sql, db/trip_wagon.sql, db/citus_distribute.sql (CREATE OR REPLACE і
#     create_distributed_function, безпечно повторювати).
set -eu
: "${COORD_ADDR:?COORD_ADDR не задано}"
WAIT_S=${WAIT_S:-300}

psqlc() { psql -v ON_ERROR_STOP=1 -h coord -U "$PG_USER" -d "$PG_DB" -qAt "$@"; }

wait_pg() {
  h=${1%:*}; p=${1##*:}; i=0
  # не pg_isready: він каже "готово" і під час initdb, коли бази ще немає (S7)
  until psql -qAtX -h "$h" -p "$p" -U "$PG_USER" -d "$PG_DB" -c 'SELECT 1' >/dev/null 2>&1; do
    i=$((i + 1))
    [ "$i" -ge "$WAIT_S" ] && { echo "citus_init: таймаут очікування $1"; exit 1; }
    sleep 1
  done
}

wait_pg coord:5432
workers=$(env | grep -E '^SHARD_[0-9]+_PRIMARY_ADDR=.+' | sort | cut -d= -f2)
[ -n "$workers" ] || { echo "citus_init: немає жодного SHARD_<N>_PRIMARY_ADDR"; exit 1; }
for w in $workers; do echo "citus_init: чекаю worker $w"; wait_pg "$w"; done

# Пароль між вузлами: ~/.pgpass на кожному вузлі (db/citus_entrypoint.sh), не pg_dist_authinfo
psqlc -c "SELECT citus_set_coordinator_host('${COORD_ADDR%:*}', ${COORD_ADDR##*:})" >/dev/null
for w in $workers; do
  psqlc -c "SELECT citus_add_node('${w%:*}', ${w##*:})" >/dev/null
done
echo "citus_init: вузли"; psqlc -c "SELECT nodename || ':' || nodeport || ' ' || noderole || ' shouldhaveshards=' || shouldhaveshards FROM pg_dist_node ORDER BY nodeid"

if [ "$(psqlc -c "SELECT to_regclass('seat_inventory') IS NULL")" = t ]; then
  echo "citus_init: schema.sql"
  psqlc -f /sql/schema.sql
fi
echo "citus_init: функції"
psqlc -f /sql/booking_functions.sql -f /sql/trip_wagon.sql -f /sql/citus_distribute.sql
echo "citus_init: готово"
