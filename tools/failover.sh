#!/bin/sh
# Failover шарда N (E6, ARCHITECTURE.md 6.3).
#   tools/failover.sh <N> [--no-kill] [--no-rejoin] | <N> --rejoin-only
# Поточний primary шарда N беремо з pg_dist_node coordinator-а (N-та група workers за groupid), standby -
# друга адреса пари SHARD_<N>_PRIMARY_ADDR / SHARD_<N>_STANDBY_ADDR з plan.py. Так скрипт працює і для
# повторного failover назад.
#  1. kill: podman stop -t 0 контейнера primary (знаходимо за опублікованим портом). Хост primary не цей:
#     ssh REMOTE_SSH@host docker (ctr у citus_lib.sh), так само stop, inspect, run і start у rejoin.
#     --no-kill: primary уже впав (chaos, відмова DC); якщо він відповідає, скрипт зупиняється
#     (два primary одночасно = split brain).
#  2. pg_promote() на standby, чекаємо кінця recovery.
#  3. citus_update_node(nodeid, standby) на coordinator (force: блокування на мертвий вузол не чекаємо),
#     метадані синхронізуються на workers.
#  4. перевірка: run_command_on_shards по seat_inventory через coordinator, усі шарди відповідають.
#     Простій = від kill до успішної перевірки (з --no-kill: від старту скрипта).
#  5. rejoin (локально, якщо не --no-rejoin): том старого primary заново заповнюється pg_basebackup з
#     нового primary (BASEBACKUP_ONLY=1 у db/citus_entrypoint.sh, слот standby_<префікс DC>_shard),
#     контейнер стартує як standby. pg_rewind не використовуємо (у практичній 5 падав).
set -eu
. "$(dirname "$0")/citus_lib.sh"
N=${1:-}
case "$N" in ''|*[!0-9]*) echo "використання: $0 <N шарда> [--no-kill] [--no-rejoin]" >&2; exit 2 ;; esac
shift
KILL=1; REJOIN=1
for a in "$@"; do
  case "$a" in --no-kill) KILL=0 ;; --no-rejoin) REJOIN=0 ;; --rejoin-only) REJOIN=only ;; *) echo "невідомий аргумент $a" >&2; exit 2 ;; esac
done
ms() { date +%s%3N; }
# wait_until <секунд> <опис> <команда...>: повторює команду раз на 0.2 с
wait_until() {
  lim=$(( $(ms) + $1 * 1000 )); what=$2; shift 2
  until "$@"; do
    [ "$(ms)" -lt "$lim" ] || { echo "failover: таймаут: $what" >&2; exit 1; }
    sleep 0.2
  done
}
promoted() { [ "$(sql_at "$STANDBY" "SELECT pg_is_in_recovery()")" = f ]; }
all_shards() { ok=$(sql "SELECT count(*) FILTER (WHERE success) FROM run_command_on_shards('seat_inventory', 'SELECT 1')" 2>/dev/null) && [ "$ok" = "$total" ]; }
streaming() { [ "$(sql_at "$STANDBY" "SELECT count(*) FROM pg_stat_replication WHERE state = 'streaming'")" -ge 1 ]; }
since() { echo "$(( $(ms) - $1 )) мс"; }
pg_up() { a=$(local_addr "$1"); $PSQL -h "${a%:*}" -p "${a##*:}" -U "$PG_USER" -d "$PG_DB" -qAtX -c 'SELECT 1' >/dev/null 2>&1; }
# контейнер, що публікує порт адреси, на хості цієї адреси
container_of() { ctr "$1" ps -a --format '{{.Names}} {{.Ports}}' | awk -v p=":${1##*:}->" 'index($0, p) {print $1; exit}'; }

row=$(sql "SELECT nodeid || ' ' || groupid || ' ' || nodename || ':' || nodeport FROM pg_dist_node
            WHERE noderole = 'primary' AND groupid > 0 ORDER BY groupid OFFSET $((N - 1)) LIMIT 1")
[ -n "$row" ] || { echo "failover: шарда $N немає в pg_dist_node" >&2; exit 1; }
set -- $row; NODEID=$1; GROUP=$2; PRIMARY=$3
A=$(plan_get "SHARD_${N}_PRIMARY_ADDR"); B=$(plan_get "SHARD_${N}_STANDBY_ADDR")
case "$PRIMARY" in "$A") STANDBY=$B ;; "$B") STANDBY=$A ;; *) echo "failover: $PRIMARY не з пари $A / $B" >&2; exit 1 ;; esac
OLD_CTR=""
if [ "$REJOIN" = only ]; then
  # --rejoin-only (E7): failover уже зроблено з --no-rejoin, поки хост старого primary був недоступний. Новий primary
  # з метаданих, старий = друга адреса пари; він міг весь цей час працювати як primary (split brain), тому
  # rejoin через pg_basebackup з нуля, а його зміни після failover відкидаються.
  STANDBY=$PRIMARY; PRIMARY=$( [ "$STANDBY" = "$A" ] && echo "$B" || echo "$A" )
  echo "failover: лише rejoin $PRIMARY як standby $STANDBY"
else
echo "failover: шард $N (groupid $GROUP, nodeid $NODEID): primary $PRIMARY, standby $STANDBY"
[ "$(sql_at "$STANDBY" "SELECT pg_is_in_recovery()")" = t ] || { echo "failover: $STANDBY не standby" >&2; exit 1; }
echo "failover: lag standby $(sql_at "$STANDBY" "SELECT coalesce(pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()), 0)") B, останній replay $(sql_at "$STANDBY" "SELECT pg_last_xact_replay_timestamp()")"

T0=$(ms)
if [ "$KILL" = 1 ]; then
  OLD_CTR=$(container_of "$PRIMARY")
  [ -n "$OLD_CTR" ] || { echo "failover: не знайшов контейнер з портом ${PRIMARY##*:}" >&2; exit 1; }
  T0=$(ms)  # простій рахуємо від stop, а не від пошуку контейнера (через ssh це до 2 с)
  ctr "$PRIMARY" ${KILL_CMD:-stop -t 0} "$OLD_CTR" >/dev/null  # E5: KILL_CMD=kill (SIGKILL)
  echo "failover: kill $OLD_CTR ($PRIMARY) kill_ms=$T0"
elif pg_up "$PRIMARY"; then
  echo "failover: primary $PRIMARY відповідає, failover скасовано (split brain); зупиніть його або дайте без --no-kill" >&2
  exit 1
fi

T1=$(ms)
sql_at "$STANDBY" "SELECT pg_promote(wait => true, wait_seconds => 60)" >/dev/null
wait_until 60 "promote $STANDBY" promoted
echo "failover: promote $STANDBY за $(since "$T1")"

T2=$(ms)
sql "SELECT citus_update_node($NODEID, '${STANDBY%:*}', ${STANDBY##*:}, force => true, lock_cooldown => 1000)" >/dev/null
echo "failover: citus_update_node за $(since "$T2")"

T3=$(ms)
total=$(sql "SELECT count(*) FROM pg_dist_shard WHERE logicalrelid = 'seat_inventory'::regclass")
wait_until 60 "шарди seat_inventory через coordinator" all_shards
echo "failover: усі $total шардів seat_inventory відповідають (перевірка $(since "$T3"))"
echo "failover: ПРОСТІЙ шарда $N $(since "$T0") (від $( [ "$KILL" = 1 ] && echo kill || echo старту скрипта) до першого успішного запиту через coordinator)"
sql "SELECT 'failover: pg_dist_node ' || string_agg(groupid || '=' || nodename || ':' || nodeport, ' ' ORDER BY groupid) FROM pg_dist_node WHERE noderole = 'primary'"
[ "$REJOIN" = 1 ] || exit 0
fi
OLD_CTR=${OLD_CTR:-$(container_of "$PRIMARY")}
[ -n "$OLD_CTR" ] || { echo "failover: rejoin: контейнер $PRIMARY не знайдено"; exit 0; }
T4=$(ms)
ctr "$PRIMARY" stop -t 10 "$OLD_CTR" >/dev/null 2>&1 || true
VOL=$(ctr "$PRIMARY" inspect "$OLD_CTR" --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql"}}{{.Name}}{{end}}{{end}}')
NET=$(ctr "$PRIMARY" inspect "$OLD_CTR" --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' | cut -d' ' -f1)
ENTRY=$(ctr "$PRIMARY" inspect "$OLD_CTR" --format '{{range .Mounts}}{{if eq .Destination "/usr/local/bin/uz-entrypoint.sh"}}{{.Source}}{{end}}{{end}}')
PREFIX=$(echo "${PRIMARY##*:}" | cut -c1)
echo "failover: rejoin $OLD_CTR як standby $STANDBY (том $VOL, мережа $NET)"
# у мережі DC-проєкту: адреса primary_conninfo від -R має бути така, як її бачить контейнер
ctr "$PRIMARY" run --rm --network "$NET" -v "$VOL:/var/lib/postgresql" -v "$ENTRY:/usr/local/bin/uz-entrypoint.sh:ro,z" \
  -e POSTGRES_USER="$PG_USER" -e POSTGRES_PASSWORD="$PGPASSWORD" -e POSTGRES_DB="$PG_DB" \
  -e UPSTREAM_ADDR="$STANDBY" -e SLOT_NAME="standby_${PREFIX}_shard" -e BASEBACKUP_ONLY=1 \
  --entrypoint /bin/sh "$CITUS_IMAGE" /usr/local/bin/uz-entrypoint.sh 2>&1 | grep '^standby:' || true
ctr "$PRIMARY" start "$OLD_CTR" >/dev/null
wait_until 300 "standby $OLD_CTR streaming" streaming
# режим sync кластера (set_sync.sh, видно на coordinator) переносимо на новий primary: ALTER SYSTEM старого
# primary лишився в його томі. Між promote і rejoin шард async (як Patroni synchronous_mode без strict).
# Повтори: одиничний таймаут psql (PGCONNECT_TIMEOUT 5 с) не має лишити шард async (E5 loss-on run2).
SYNC_WANT=${SYNC_NAMES-$(sql "SHOW synchronous_standby_names")}
sync_set() {
  [ "$(sql_at "$STANDBY" "SHOW synchronous_standby_names")" = "$SYNC_WANT" ] && return 0
  sql_at "$STANDBY" "ALTER SYSTEM SET synchronous_standby_names = '$SYNC_WANT'" >/dev/null &&
    sql_at "$STANDBY" "SELECT pg_reload_conf()" >/dev/null && sleep 1 &&
    echo "failover: synchronous_standby_names='$SYNC_WANT' на $STANDBY"
}
for i in 1 2 3 4 5; do sync_set 2>/dev/null && break; [ "$i" = 5 ] && { echo "failover: УВАГА synchronous_standby_names на $STANDBY не встановлено" >&2; exit 3; }; sleep 2; done
echo "failover: rejoin за $(since "$T4"): $(sql_at "$STANDBY" "SELECT string_agg(application_name || ' ' || state || ' ' || sync_state, ', ') FROM pg_stat_replication")"
echo "failover: $PRIMARY у recovery: $(sql_at "$PRIMARY" "SELECT pg_is_in_recovery()")"
