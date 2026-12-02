#!/bin/sh
# Smoke: curl /healthz (або аналог) кожного HTTP-сервісу кожного DC за ролями з .env.
# Використання: deploy/smoke.sh dc-a dc-b dc-c   (127.0.0.1, бо всі DC на цьому хості)
fail=0
check() {  # dc назва порт шлях
  code=$(curl -s -o /dev/null -m 3 -w '%{http_code}' "http://127.0.0.1:$3$4")
  printf '%-5s %-18s :%-6s %-10s %s\n' "$1" "$2" "$3" "$4" "$code"
  [ "$code" = 200 ] || fail=1
}
for dc in "$@"; do
  env=deploy/hosts/$dc.env
  get() { grep "^$1=" "$env" | cut -d= -f2; }
  for role in $(get ROLES | tr , ' '); do
    case $role in
      edge-stub) check "$dc" nginx "$(get EDGE_PORT)" /healthz ;;
      edge)      check "$dc" nginx "$(get EDGE_PORT)" /healthz
                 check "$dc" booking-api "$(get BOOKING_PORT)" /healthz
                 check "$dc" admission "$(get ADMISSION_PORT)" /healthz
                 check "$dc" search-api "$(get SEARCH_PORT)" /healthz ;;
      services)  check "$dc" payment-mock "$(get PAYMENT_PORT)" /healthz
                 check "$dc" hold-expirer "$(get EXPIRER_PORT)" /healthz ;;
      obs)       check "$dc" prometheus "$(get PROMETHEUS_PORT)" /-/healthy
                 check "$dc" postgres-exporter "$(get PG_EXPORTER_PORT)" /metrics ;;
    esac
  done
done
exit $fail
