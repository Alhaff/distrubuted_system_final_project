#!/bin/sh
# Обгортка entrypoint образу Citus (ролі coord, coord-standby, shard-primary, shard-standby).
# 1. Пише ~/.pgpass користувача postgres з POSTGRES_USER / POSTGRES_PASSWORD: з'єднання між вузлами
#    (coordinator і workers, делегування з worker-а, підписки logical replication при переміщенні шардів,
#    walreceiver standby) іде через libpq сервера, а pg_hba вимагає пароль для всіх адрес, крім 127.0.0.1.
#    pg_dist_authinfo на workers не синхронізується, тому на нього не покладаємось.
# 2. Режим standby (S7): якщо задано UPSTREAM_ADDR (host:port primary з .env) і каталог даних порожній,
#    робить pg_basebackup -R зі слотом SLOT_NAME. Далі звичайний старт: standby.signal від -R.
#    Повторний старт з наявними даними нічого не копіює. Після promote вузол лишається primary.
# 3. BASEBACKUP_ONLY=1: лише крок 2 і вихід (tools/failover.sh повертає старий primary як standby).
set -eu
home=/var/lib/postgresql
PGDATA=${PGDATA:-$home/18/docker}
printf '*:*:*:%s:%s\n' "${POSTGRES_USER:-postgres}" "${POSTGRES_PASSWORD:-}" > "$home/.pgpass"
chown postgres:postgres "$home/.pgpass"
chmod 600 "$home/.pgpass"

basebackup() {
  h=${UPSTREAM_ADDR%:*}; p=${UPSTREAM_ADDR##*:}; slot=${SLOT_NAME:?SLOT_NAME не задано}
  u=${POSTGRES_USER:-postgres}; db=${POSTGRES_DB:-$u}
  echo "standby: чекаю primary $UPSTREAM_ADDR"
  i=0
  # не pg_isready: він каже "готово", поки initdb primary ще не створив базу
  until gosu postgres psql -qAtX -h "$h" -p "$p" -U "$u" -d "$db" -c 'SELECT 1' >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -ge "${WAIT_S:-600}" ] && { echo "standby: таймаут очікування $UPSTREAM_ADDR"; exit 1; }
    sleep 1
  done
  # слот міг лишитись від попереднього standby з тим самим іменем
  gosu postgres psql -qAtX -h "$h" -p "$p" -U "$u" -d "$db" -c \
    "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = '$slot' AND NOT active" >/dev/null
  rm -rf "$PGDATA"
  mkdir -p "$PGDATA"
  chown postgres:postgres "$PGDATA"
  chmod 700 "$PGDATA"
  echo "standby: pg_basebackup з $UPSTREAM_ADDR, слот $slot"
  t0=$(date +%s)
  gosu postgres pg_basebackup -h "$h" -p "$p" -U "$u" -D "$PGDATA" -R -X stream -C -S "$slot" -c fast
  echo "standby: pg_basebackup за $(( $(date +%s) - t0 )) с"
}

if [ -n "${UPSTREAM_ADDR:-}" ] && { [ "${BASEBACKUP_ONLY:-0}" = 1 ] || [ ! -s "$PGDATA/PG_VERSION" ]; }; then
  basebackup
fi
[ "${BASEBACKUP_ONLY:-0}" = 1 ] && exit 0
exec docker-entrypoint.sh "$@"
