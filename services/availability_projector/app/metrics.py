"""Метрики Availability Projector (contracts/observability.md, розділ "Події")."""
import os

from prometheus_client import Counter, Gauge, Histogram

DC = os.environ.get("DC_NAME", "local")
LAG_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)

# result: applied, duplicate (подія вже в recent_event_ids), unknown_trip (немає документа availability,
# наприклад тестові рейси Booking API; не застосовується, документ не створюється)
applied_total = Counter("projector_applied_total", "Застосовані події", ["dc", "type", "result"])
lag_seconds = Histogram("projector_lag_seconds", "now - occurred_at_ms у момент застосування", ["dc"],
                        buckets=LAG_BUCKETS)
consumer_lag = Gauge("projector_consumer_lag", "Відставання в повідомленнях", ["dc", "partition"])
errors_total = Counter("projector_errors_total", "Помилки", ["dc", "kind"])
batch_seconds = Histogram("projector_batch_seconds", "Запис пачки в Mongo з інвалідацією кешу", ["dc"],
                          buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))

for k in ("mongo", "kafka", "decode", "redis"):
    errors_total.labels(DC, k)
