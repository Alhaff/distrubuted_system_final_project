#!/bin/sh
# Одноразово при старті ролі events (redpanda-init): чекає брокер за KAFKA_ADDR і створює топік
# seat-events (contracts/events.md: 6 партицій, retention 24 год). Повторний запуск безпечний:
# існуючий топік лише отримує retention, автостворення топіків вимикається щоразу.
set -u
RPK="rpk -X brokers=${KAFKA_ADDR} -X admin.hosts=${KAFKA_ADMIN_ADDR}"
TOPIC=seat-events
PARTITIONS=6
RETENTION_MS=86400000

i=0
until $RPK cluster health 2>/dev/null | grep -Eq 'Healthy:[[:space:]]+true'; do
  i=$((i + 1))
  [ "$i" -ge 60 ] && { echo "topic_init: брокер ${KAFKA_ADDR} не готовий за 120 с" >&2; exit 1; }
  sleep 2
done

$RPK cluster config set auto_create_topics_enabled false >/dev/null
if $RPK topic describe "$TOPIC" >/dev/null 2>&1; then
  $RPK topic alter-config "$TOPIC" --set retention.ms=$RETENTION_MS >/dev/null
  have=$($RPK topic describe "$TOPIC" -p | grep -c '^[0-9]')
  if [ "$have" -lt "$PARTITIONS" ]; then
    $RPK topic add-partitions "$TOPIC" --num $((PARTITIONS - have))
  fi
  echo "topic_init: $TOPIC уже є, retention.ms=$RETENTION_MS"
else
  $RPK topic create "$TOPIC" -p $PARTITIONS -r 1 -c retention.ms=$RETENTION_MS
fi
$RPK topic describe "$TOPIC" -p
