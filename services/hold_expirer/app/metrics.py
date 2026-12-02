"""Метрики Hold Expirer (contracts/observability.md)."""
import os

from prometheus_client import Counter, Histogram

DC = os.environ.get("DC_NAME", "local")
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5)

released_seats_total = Counter("expirer_released_seats_total", "Звільнено місць", ["dc"])
cycle_seconds = Histogram("expirer_cycle_seconds", "Один прохід", ["dc"], buckets=BUCKETS)
# Додаткові (не в observability.md): результати book_release і помилки циклу
holds_total = Counter("expirer_holds_total", "Результати book_release", ["dc", "result"])
cycle_errors_total = Counter("expirer_cycle_errors_total", "Помилки циклу", ["dc"])

# мітки dc створюються одразу, щоб у Prometheus було видно 0, а не відсутній ряд
released_seats_total.labels(DC)
cycle_errors_total.labels(DC)
