#!/usr/bin/env bash
# Перевірка хоста перед розгортанням DC (S10, чекліст helper.md "Чекліст налаштування кожного хоста").
#   deploy/check_host.sh [--inventory INV] [--dc dc-a ...]
# INV: deploy/inventory.yml, якщо є, інакше deploy/inventory.local.yml (або INVENTORY з оточення).
# Свої DC: --dc, інакше ті, чий host = tailscale ip -4 або інша адреса цього хоста (S11), інакше
# (локальний стенд) усі DC з host.containers.internal / 127.0.0.1 / localhost.
# Вивід: таблиця перевірка | OK / WARN / FAIL / SKIP | деталі. Код виходу 1, якщо є хоч один FAIL.
# Пороги: MIN_FREE_MB (2048) вільної RAM, MAX_OFFSET_MS (50) розбіжність годинника.
set -uo pipefail
export LC_ALL=${LC_ALL:-C.UTF-8}
cd "$(dirname "$0")/.."

INV=${INVENTORY:-}
DCS_ARG=()
while [ $# -gt 0 ]; do
  case $1 in
    --inventory) INV=$2; shift 2 ;;
    --dc) DCS_ARG+=("$2"); shift 2 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "невідомий аргумент $1" >&2; exit 2 ;;
  esac
done
[ -n "$INV" ] || { [ -f deploy/inventory.yml ] && INV=deploy/inventory.yml || INV=deploy/inventory.local.yml; }
MIN_FREE_MB=${MIN_FREE_MB:-2048}
MAX_OFFSET_MS=${MAX_OFFSET_MS:-50}
PLAN="python3 deploy/plan.py $INV"

FAILS=0
pad() { local s=$1 n=$2; printf '%s%*s' "$s" $((n > ${#s} ? n - ${#s} : 0)) ''; }  # ${#s} у символах
row() {  # перевірка статус деталі
  printf '%s %s %s\n' "$(pad "$1" 26)" "$(pad "$2" 4)" "$3"
  [ "$2" = FAIL ] && FAILS=$((FAILS + 1))
  return 0
}
have() { command -v "$1" >/dev/null 2>&1; }
is_local() { case $1 in host.containers.internal|127.0.0.1|localhost) return 0 ;; esac; return 1; }

# name host з інвентаря (усі, і клієнт без ролей)
mapfile -t HOSTS < <(python3 -c 'import sys, yaml
for d in yaml.safe_load(open(sys.argv[1]))["dcs"]: print(d["name"], d["host"])' "$INV")
TS_IP=""
have tailscale && TS_IP=$(tailscale ip -4 2>/dev/null | head -1)
MY_IPS=" $TS_IP $(hostname -I 2>/dev/null) "   # S11: усі DC інвентаря можуть бути на цьому хості
is_me() { [ -n "$1" ] && [[ "$MY_IPS" == *" $1 "* ]]; }
MINE=("${DCS_ARG[@]}")
if [ ${#MINE[@]} -eq 0 ]; then
  for h in "${HOSTS[@]}"; do
    set -- $h
    if is_me "$2" || is_local "$2"; then MINE+=("$1"); fi
  done
fi

printf '%s %s %s\n' "$(pad перевірка 26)" "$(pad стан 4)" "деталі"
printf '%s\n' "-------------------------- ---- ------"
row "інвентар" OK "$INV, свої DC: ${MINE[*]:-немає}"
[ ${#MINE[@]} -gt 0 ] || row "свої DC" FAIL "жоден host інвентаря не збігається з цим хостом (tailscale ip -4: ${TS_IP:-немає}), задай --dc"

# 1. rootless podman і сокет (роль hostmon)
if have podman; then
  rl=$(podman info --format '{{.Host.Security.Rootless}}' 2>/dev/null)
  [ "$rl" = true ] && row "podman rootless" OK "$(podman --version)" || row "podman rootless" FAIL "rootless=$rl"
  if systemctl --user is-active -q podman.socket 2>/dev/null; then
    row "podman.socket (hostmon)" OK "${XDG_RUNTIME_DIR:-/run/user/$UID}/podman/podman.sock"
  else
    row "podman.socket (hostmon)" FAIL "systemctl --user enable --now podman.socket"
  fi
else
  row "podman rootless" FAIL "podman не встановлено"
fi
have podman-compose && row "podman-compose" OK "$(podman-compose --version 2>/dev/null | grep -i 'podman-compose' | head -1)" \
                    || row "podman-compose" FAIL "не встановлено"

# 2. Вільні порти своїх DC (або вже зайняті контейнерами цього ж DC) і ефемерний діапазон
read -r EPH_LO EPH_HI < /proc/sys/net/ipv4/ip_local_port_range
RESERVED=$(cat /proc/sys/net/ipv4/ip_local_reserved_ports)
in_reserved() {  # порт у ip_local_reserved_ports ("a-b,c,...")
  local p=$1 r IFS=,
  for r in $RESERVED; do
    case $r in *-*) [ "$p" -ge "${r%-*}" ] && [ "$p" -le "${r#*-}" ] && return 0 ;; *) [ "$p" = "$r" ] && return 0 ;; esac
  done
  return 1
}
LISTEN=$(ss -Hltn 2>/dev/null | awk '{print $4}' | sed 's/.*://' | sort -u)
NEED_RESERVE=()
for dc in "${MINE[@]}"; do
  ours=$(podman ps --filter "label=io.podman.compose.project=$dc" --format '{{.Ports}}' 2>/dev/null)
  busy=() mine=0 total=0
  for kv in $($PLAN --ports "$dc"); do
    p=${kv#*=}; total=$((total + 1))
    if grep -qx "$p" <<<"$LISTEN"; then
      if grep -q ":$p->" <<<"$ours"; then mine=$((mine + 1)); else busy+=("${kv%%=*}=$p"); fi
    fi
    if [ "$p" -ge "$EPH_LO" ] && [ "$p" -le "$EPH_HI" ] && ! in_reserved "$p"; then NEED_RESERVE+=("$p"); fi
  done
  if [ ${#busy[@]} -eq 0 ]; then
    row "порти $dc" OK "$total портів вільні або в контейнерах $dc ($mine)"
  else
    row "порти $dc" FAIL "зайняті чужими процесами: ${busy[*]}"
  fi
done
if [ ${#NEED_RESERVE[@]} -eq 0 ]; then
  row "ефемерні порти" OK "порти DC поза $EPH_LO-$EPH_HI або в ip_local_reserved_ports"
else
  list=$(printf '%s\n' "${NEED_RESERVE[@]}" | sort -n | paste -sd,)
  row "ефемерні порти" FAIL "${#NEED_RESERVE[@]} портів DC у $EPH_LO-$EPH_HI: вихідне з'єднання може зайняти порт до старту контейнера"
  echo "      sudo sysctl -w net.ipv4.ip_local_reserved_ports=${RESERVED:+$RESERVED,}$list"
  echo "      назавжди: echo 'net.ipv4.ip_local_reserved_ports = ${RESERVED:+$RESERVED,}$list' | sudo tee /etc/sysctl.d/90-uz.conf"
fi

# 3. firewalld: tailscale0 у зоні trusted
all_local=1
for h in "${HOSTS[@]}"; do set -- $h; is_local "$2" || is_me "$2" || all_local=0; done
if [ $all_local = 1 ]; then
  row "firewalld tailscale0" SKIP "усі DC інвентаря на цьому хості, Tailscale не потрібен"
elif ! systemctl is-active -q firewalld 2>/dev/null; then
  row "firewalld tailscale0" OK "firewalld не запущено"
else
  zone=$(firewall-cmd --get-zone-of-interface=tailscale0 2>/dev/null)
  [ "$zone" = trusted ] && row "firewalld tailscale0" OK "зона trusted" \
    || row "firewalld tailscale0" FAIL "зона '${zone:-немає}': sudo firewall-cmd --zone=trusted --add-interface=tailscale0 --permanent && sudo firewall-cmd --reload"
fi

# 4. chrony: розбіжність годинника
if have chronyc && out=$(chronyc tracking 2>/dev/null); then
  sys=$(awk -F': ' '/^System time/ {print $2}' <<<"$out")
  leap=$(awk -F': ' '/^Leap status/ {print $2}' <<<"$out")
  ms=$(awk '{printf "%.3f", $1 * 1000}' <<<"$sys")
  if awk -v m="$ms" -v lim="$MAX_OFFSET_MS" 'BEGIN {exit !(m < lim)}' && [ "$leap" = Normal ]; then
    row "chrony offset" OK "$ms мс ($leap)"
  else
    row "chrony offset" FAIL "$ms мс, leap: $leap (поріг $MAX_OFFSET_MS мс)"
  fi
else
  row "chrony offset" FAIL "chronyc tracking недоступний"
fi

# 5. Сон вимкнено, живлення
if [ "$(systemctl is-enabled suspend.target 2>/dev/null)" = masked ]; then
  row "сон" OK "suspend.target masked"
elif have gsettings && [ "$(gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 2>/dev/null)" = "'nothing'" ]; then
  row "сон" OK "GNOME: без сну від мережі (кришка: HandleLidSwitch у logind)"
else
  row "сон" FAIL "sudo systemctl mask sleep.target suspend.target або GNOME: Power, Automatic Suspend off"
fi
ac=$(cat /sys/class/power_supply/A{C,DP}*/online 2>/dev/null | head -1)
case $ac in
  1) row "живлення" OK "від мережі" ;;
  0) row "живлення" WARN "від батареї" ;;
  *) row "живлення" SKIP "немає датчика AC" ;;
esac

# 6. Вільна RAM
avail=$(awk '/^MemAvailable/ {print int($2 / 1024)}' /proc/meminfo)
[ "$avail" -ge "$MIN_FREE_MB" ] && row "вільна RAM" OK "$avail МБ (поріг $MIN_FREE_MB МБ)" \
  || row "вільна RAM" FAIL "$avail МБ < $MIN_FREE_MB МБ"

# 7. tailscale ping до інших хостів інвентаря: прямо чи через DERP
for h in "${HOSTS[@]}"; do
  set -- $h; name=$1 host=$2
  is_local "$host" && continue
  is_me "$host" && continue
  if ! have tailscale; then row "tailscale ping $name" FAIL "tailscale не встановлено"; continue; fi
  out=$(tailscale ping -c 3 --timeout 3s "$host" 2>&1 | grep -m1 '^pong')
  if [ -z "$out" ]; then
    row "tailscale ping $name" FAIL "$host не відповідає"
  elif grep -q 'via DERP' <<<"$out"; then
    row "tailscale ping $name" WARN "через relay: ${out#*via } (tailscale netcheck)"
  else
    row "tailscale ping $name" OK "напряму: ${out#*via }"
  fi
done
[ $all_local = 1 ] && row "tailscale ping" SKIP "усі DC інвентаря на цьому хості"

echo
[ $FAILS -eq 0 ] && echo "усе OK" || echo "FAIL: $FAILS"
exit $((FAILS > 0))
