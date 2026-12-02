#!/bin/sh
# Підставляє змінні оточення в шаблон і запускає Prometheus (образ без envsubst, лише busybox sed).
set -eu
out=/prometheus/prometheus.yml
cp /etc/prometheus/prometheus.yml.template "$out"
for v in DC_NAME HOST_ADDR BOOKING_PORT ADMISSION_PORT SEARCH_PORT PAYMENT_PORT EXPIRER_PORT RELAY_PORT PROJECTOR_PORT PG_EXPORTER_PORT; do
  eval "val=\${$v}"
  sed -i "s|\${$v}|$val|g" "$out"
done
exec /bin/prometheus --config.file="$out" --storage.tsdb.path=/prometheus \
  --storage.tsdb.retention.time=7d --web.enable-lifecycle
