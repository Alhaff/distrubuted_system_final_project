#!/usr/bin/env bash
# Демо: відрізати DC від мережі і повернути (кнопки панелі "Під капотом" через tools/demo_ctl.py).
#   tools/demo_dc.sh cut <dc>     розділ мережі як в E7, потім реакція оператора: set_sync off і failover шарда
#   tools/demo_dc.sh heal <dc>    мережа назад, rejoin старого primary, set_sync on, primary шарда назад у <dc>
#   tools/demo_dc.sh state        для кожного DC: cut або up (є правила DROP на VM)
# Розділ: iptables -t raw DROP на tailscale0 VM, як в E7, але ssh (порт 22) з хоста, де запущено скрипт,
# лишається відкритим: так heal знімає правила одразу, а не за таймером. Решта трафіку (PG, Mongo, Redpanda,
# Redis, nginx) з цього хоста теж відкидається, тож вхід на ноутбуці бачить DC мертвим.
# Страховка: правила знімаються самі через SAFETY_S с (systemd-run на VM), навіть якщо ноутбук зник.
# dc-c не відрізаємо: там coordinator Citus, автоматичного failover coordinator-а немає (E7 теж лише dc-a, dc-b).
# Рядки з префіксом "крок:" панель показує в журналі.
set -u
cmd=${1:-}; TARGET=${2:-}
cd "$(dirname "$0")/.."
export INVENTORY=${INVENTORY:-deploy/inventory.yml}
export REMOTE_SSH=${REMOTE_SSH:-azureuser}
SAFETY_S=${SAFETY_S:-900}
. tools/citus_lib.sh
PLAN="python3 deploy/plan.py $INVENTORY"
key() { echo "$1" | tr a-z- A-Z_; }
get() { $PLAN --get "$1" --local; }
say() { echo "крок: $*"; }
ms() { date +%s%3N; }
SELF=$(python3 -c 'import sys, yaml; print(*[d["host"] for d in yaml.safe_load(open(sys.argv[1]))["dcs"] if not d.get("db", True)])' "$INVENTORY")
on_vm() { timeout 30 ssh -o BatchMode=yes -o ConnectTimeout=5 "$REMOTE_SSH@$1" "$2"; }

RULES_IN="PREROUTING -i tailscale0 -j DROP"
RULES_OUT="OUTPUT -o tailscale0 -j DROP"
SSH_IN="PREROUTING -i tailscale0 -s $SELF -p tcp --dport 22 -j ACCEPT"
SSH_OUT="OUTPUT -o tailscale0 -d $SELF -p tcp --sport 22 -j ACCEPT"
is_cut() { on_vm "$1" "sudo iptables -t raw -C $RULES_IN 2>/dev/null" && echo cut || echo up; }

if [ "$cmd" = state ]; then
  for dc in $($PLAN --role edge); do
    echo "$dc $(is_cut "$(get "$(key "$dc")_HOST")")"
  done
  exit 0
fi

case "$TARGET" in dc-a|dc-b) ;; *) echo "відрізати можна dc-a або dc-b" >&2; exit 2 ;; esac
THOST=$(get "$(key "$TARGET")_HOST")
TEDGE=$(get "$(key "$TARGET")_EDGE_ADDR")
NSHARDS=$(sql "SELECT count(*) FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0")
primary_of() { sql "SELECT nodename || ':' || nodeport FROM pg_dist_node WHERE noderole = 'primary' AND groupid > 0 ORDER BY groupid OFFSET $(($1 - 1)) LIMIT 1"; }
shards_on_target() { local n; for n in $(seq "$NSHARDS"); do [ "$(primary_of "$n" | cut -d: -f1)" = "$THOST" ] && echo "$n"; done; }
home_of() { plan_get "SHARD_${1}_PRIMARY_ADDR" | cut -d: -f1; }   # DC, де шард живе за планом
STATE=${DEMO_STATE:-$HOME/.cache/uz-demo}; mkdir -p "$STATE"
t0=$(ms)
el() { echo "$(( ($(ms) - t0) / 1000 )) с"; }

if [ "$cmd" = cut ]; then
  [ "$(is_cut "$THOST")" = cut ] && { say "$TARGET уже відрізано"; exit 0; }
  lost=$(shards_on_target | tr '\n' ' ')
  echo "$lost" > "$STATE/$TARGET.shards"
  say "відрізаю $TARGET від мережі (iptables DROP на tailscale0), primary шардів: ${lost:-немає}"
  on_vm "$THOST" "sudo systemd-run --quiet --on-active=$SAFETY_S --unit=uz-demo-heal-\$(date +%s) /bin/sh -c 'iptables -t raw -D $RULES_IN; iptables -t raw -D $RULES_OUT; iptables -t raw -D $SSH_IN; iptables -t raw -D $SSH_OUT' &&
    sudo iptables -t raw -I PREROUTING -i tailscale0 -j DROP && sudo iptables -t raw -I OUTPUT -o tailscale0 -j DROP &&
    sudo iptables -t raw -I $SSH_IN && sudo iptables -t raw -I $SSH_OUT" || { say "не вдалося поставити правила"; exit 1; }
  say "мережу відрізано, страховка зніме правила через $((SAFETY_S / 60)) хв"
  say "оператор: синхронну реплікацію вимикаю (інакше COMMIT чекає standby за розривом)"
  PGCONNECT_TIMEOUT=2 tools/set_sync.sh off > "$STATE/$TARGET.sync_off.log" 2>&1
  say "sync off за $(el)"
  # усі втрачені шарди паралельно: перевірка в failover.sh чекає, поки відповідають усі шарди
  declare -A pid
  for n in $lost; do
    say "failover шарда $n: promote standby в іншому DC"
    tools/failover.sh "$n" --no-kill --no-rejoin > "$STATE/$TARGET.failover_$n.log" 2>&1 & pid[$n]=$!
  done
  fail=0
  for n in $lost; do
    wait "${pid[$n]}"; rc=$?
    [ $rc = 0 ] && say "шард $n: новий primary $(primary_of "$n"), $(el) від розриву" \
      || { say "failover шарда $n FAIL: $(tail -1 "$STATE/$TARGET.failover_$n.log")"; fail=1; }
  done
  [ $fail = 0 ] || exit 1
  say "готово: $TARGET відрізано, продаж іде через інші DC"
  exit 0
fi

if [ "$cmd" = heal ]; then
  say "повертаю мережу $TARGET"
  on_vm "$THOST" "sudo iptables -t raw -D $RULES_IN; sudo iptables -t raw -D $RULES_OUT; sudo iptables -t raw -D $SSH_IN; sudo iptables -t raw -D $SSH_OUT;
    for u in \$(systemctl list-units --plain --no-legend 'uz-demo-heal-*' | awk '{print \$1}'); do sudo systemctl stop \$u; done; true"
  until [ "$(curl -s -m 3 -o /dev/null -w '%{http_code}' "http://$TEDGE/healthz")" = 200 ]; do sleep 1; done
  say "мережа $TARGET є, nginx відповідає ($(el))"
  lost=$(cat "$STATE/$TARGET.shards" 2>/dev/null)
  for n in $lost; do
    say "шард $n: старий primary у $TARGET стає standby (pg_basebackup з нового primary)"
    tools/failover.sh "$n" --rejoin-only > "$STATE/$TARGET.rejoin_$n.log" 2>&1 || { say "rejoin шарда $n FAIL: $(tail -1 "$STATE/$TARGET.rejoin_$n.log")"; exit 1; }
  done
  say "синхронну реплікацію вмикаю"
  tools/set_sync.sh on > "$STATE/$TARGET.sync_on.log" 2>&1
  # розклад як до відрізання: primary кожного шарда у своєму DC (інакше наступне відрізання втратить обидва)
  for n in $(seq "$NSHARDS"); do
    home=$(home_of "$n")
    if [ "$(primary_of "$n" | cut -d: -f1)" != "$home" ]; then
      say "шард $n: плановий failover назад (primary знову в DC за планом)"
      tools/failover.sh "$n" > "$STATE/$TARGET.back_$n.log" 2>&1 || { say "плановий failover шарда $n FAIL: $(tail -1 "$STATE/$TARGET.back_$n.log")"; exit 1; }
      tools/set_sync.sh on > /dev/null 2>&1
    fi
  done
  rm -f "$STATE/$TARGET.shards"
  say "готово: $TARGET повернуто за $(el), розклад шардів як до відрізання"
  exit 0
fi
echo "використання: $0 cut|heal dc-a|dc-b | state" >&2; exit 2
