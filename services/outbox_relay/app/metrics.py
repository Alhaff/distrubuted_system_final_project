"""Метрики Outbox Relay (contracts/observability.md, розділ "Події")."""
import os

from prometheus_client import Counter, Gauge, Histogram

DC = os.environ.get("DC_NAME", "local")
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5)

published_total = Counter("relay_published_total", "Опубліковано подій", ["dc"])
batch_seconds = Histogram("relay_batch_seconds", "Один цикл SELECT, produce, UPDATE", ["dc"], buckets=BUCKETS)
outbox_backlog = Gauge("relay_outbox_backlog", "Неопубліковані рядки outbox", ["dc"])
# помилки циклу (PG або брокер)
errors_total = Counter("relay_errors_total", "Помилки циклу", ["dc", "kind"])

published_total.labels(DC)
outbox_backlog.labels(DC)
for k in ("pg", "kafka"):
    errors_total.labels(DC, k)
