#!/usr/bin/env bash
# Відмови для експериментів і демо (S10, helper.md "Як зіграти відмову DC").
#   tools/chaos.sh stop|pause|unpause|start <контейнер>   один контейнер (podman)
#   tools/chaos.sh dc-down|dc-up <dc>                    весь DC-проєкт: podman-compose -p <dc> stop / start
#   tools/chaos.sh net-down|net-up                       мережевий розділ хоста: sudo tailscale down / up
#   tools/chaos.sh log                                   останні записи журналу
# Кожна дія пишеться в results/chaos.log (UTC ISO з мс, epoch мс, дія, ціль, код, тривалість) і, якщо
# Grafana ролі obs доступна, анотацією з тегом chaos на дашборді UZ Booking (/d/uz-main).
# INVENTORY (deploy/inventory.yml або inventory.local.yml), GRAFANA_ADDR (за замовчуванням з plan.py:
# DC з роллю obs), GRAFANA_AUTH (admin:admin).
set -uo pipefail
shopt -s extglob
cd "$(dirname "$0")/.."

[ -n "${INVENTORY:-}" ] || { [ -f deploy/inventory.yml ] && INVENTORY=deploy/inventory.yml || INVENTORY=deploy/inventory.local.yml; }
PLAN="python3 deploy/plan.py $INVENTORY"
LOG=results/chaos.log
mkdir -p results

usage() { sed -n '2,10p' "$0"; exit 2; }
[ $# -ge 1 ] || usage
action=$1 target=${2:-}

grafana_addr() {
  [ -n "${GRAFANA_ADDR:-}" ] && { echo "$GRAFANA_ADDR"; return; }
  local obs; obs=$($PLAN --role obs 2>/dev/null | awk '{print $1}')
  [ -n "$obs" ] || return 1
  $PLAN --get "$(echo "$obs" | tr a-z- A-Z_)_GRAFANA_ADDR" --local 2>/dev/null
}

# Анотація ставиться до дії (dc-down DC з obs вимикає саму Grafana); якщо Grafana тоді недоступна
# (dc-up DC з obs), ще раз після дії, до 60 с, поки Grafana стартує. Час анотації = початок дії.
annotate() {  # epoch_ms text; код 0, якщо Grafana прийняла
  local g; g=$(grafana_addr) || return 1
  [ -n "$g" ] || return 1
  [ "$(curl -s -m 2 -o /dev/null -w '%{http_code}' -u "${GRAFANA_AUTH:-admin:admin}" \
    -H 'Content-Type: application/json' -X POST "http://$g/api/annotations" \
    -d "{\"time\": $1, \"tags\": [\"chaos\", \"$action\"], \"text\": \"$2\"}")" = 200 ]
}

record() {  # rc started_ms
  local now_ms iso dur
  now_ms=$(date +%s%3N)
  iso=$(date -u -d "@${2:0:-3}.${2: -3}" +%Y-%m-%dT%H:%M:%S.%3NZ)
  dur=$(( now_ms - $2 ))
  printf '%s\t%s\t%s\t%s\trc=%s\t%s ms\n' "$iso" "$2" "$action" "${target:--}" "$1" "$dur" | tee -a "$LOG"
  if [ "$ANNOTATED" = 0 ] && [[ $action == @(dc-up|net-up|start|unpause) ]] && [ -n "$(grafana_addr)" ]; then
    for _ in $(seq 30); do annotate "$2" "$action ${target}" && break; sleep 2; done
  fi
}

compose_dc() {  # dc stop|start
  local dc=$1 op=$2
  [ -f "deploy/hosts/$dc.env" ] || { echo "немає deploy/hosts/$dc.env (python3 deploy/plan.py $INVENTORY)" >&2; return 2; }
  # shellcheck disable=SC2046
  podman-compose -p "$dc" --env-file "deploy/hosts/$dc.env" $($PLAN --files "$dc") "$op" >/dev/null 2>&1
  local rc=$?
  # podman-compose stop / start повертає 0 і тоді, коли частина контейнерів не змінила стан: звіряємо
  local want; [ "$op" = stop ] && want=running || want=exited
  local left; left=$(podman ps -a --filter "label=io.podman.compose.project=$dc" --filter "status=$want" \
    --format '{{.Names}}' | grep -v -- '-init_' | grep -v '_k6_' || true)
  if [ -n "$left" ]; then echo "$dc: не $op: $(echo $left)" >&2; [ $rc = 0 ] && rc=1; fi
  return $rc
}

started=$(date +%s%3N)
ANNOTATED=0
case $action in stop|pause|unpause|start|dc-down|dc-up|net-down|net-up)
  annotate "$started" "$action ${target:-tailscale0}" && ANNOTATED=1 ;;
esac
case $action in
  stop|pause|unpause|start)
    [ -n "$target" ] || usage
    podman "$action" "$target" >/dev/null; rc=$? ;;
  dc-down)
    [ -n "$target" ] || usage
    compose_dc "$target" stop; rc=$? ;;
  dc-up)
    [ -n "$target" ] || usage
    compose_dc "$target" start; rc=$? ;;
  net-down)
    target=tailscale0; sudo tailscale down; rc=$? ;;
  net-up)
    target=tailscale0; sudo tailscale up; rc=$? ;;
  log)
    tail -n "${target:-20}" "$LOG" 2>/dev/null; exit 0 ;;
  *) usage ;;
esac
record "$rc" "$started"
exit "$rc"
