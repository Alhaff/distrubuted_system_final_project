#!/bin/sh
# Синхронна або асинхронна фізична реплікація на всіх primary Citus (E5).
#   tools/set_sync.sh on|off
# Primary беремо з pg_dist_node coordinator-а (coordinator і workers noderole=primary), а не з .env:
# після tools/failover.sh primary шарда вже інший.
# on:  synchronous_standby_names = '*' (будь-який підключений standby) і pg_reload_conf().
#      Primary без підключеного standby пропускаємо: інакше кожен COMMIT на ньому чекав би вічно.
# off: synchronous_standby_names = '' і pg_reload_conf(). Недоступні вузли пропускаються (код 1).
# Наприкінці друкує sync_state кожної пари. Мітку PG_SYNC у Booking API скрипт експерименту
# виставляє окремо (contracts/roles.md).
set -eu
. "$(dirname "$0")/citus_lib.sh"
mode=${1:-}
case "$mode" in on) val='*' ;; off) val='' ;; *) echo "використання: $0 on|off" >&2; exit 2 ;; esac

nodes=$(sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' AND isactive ORDER BY groupid")
rc=0
for n in $nodes; do
  if [ "$mode" = on ] && [ "$(sql_at "$n" "SELECT count(*) FROM pg_stat_replication WHERE state = 'streaming'")" = 0 ]; then
    echo "set_sync: $n без підключеного standby, пропускаю"; rc=1; continue
  fi
  # недоступний вузол (E7: DC за розділом мережі) пропускаємо, решту налаштовуємо
  sql_at "$n" "ALTER SYSTEM SET synchronous_standby_names = '$val'" >/dev/null 2>&1 \
    || { echo "set_sync: $n недоступний, пропускаю"; rc=1; continue; }
  sql_at "$n" "SELECT pg_reload_conf()" >/dev/null
done
sleep 1
for n in $nodes; do
  st=$(sql_at "$n" "SELECT coalesce(string_agg(application_name || '=' || sync_state, ' '), 'standby немає') FROM pg_stat_replication" 2>/dev/null) \
    || { echo "$n  недоступний"; continue; }
  echo "$n  synchronous_standby_names='$(sql_at "$n" "SHOW synchronous_standby_names")'  $st"
done
exit $rc
