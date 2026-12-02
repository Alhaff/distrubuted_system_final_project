"""Метрики Booking API (contracts/observability.md)."""
import os

from prometheus_client import Counter, Gauge, Histogram

DC = os.environ.get("DC_NAME", "local")
SERVICE = "booking"
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5)
BYTES_BUCKETS = (64, 128, 256, 512, 1024, 2048, 4096, 16384)

http_requests_total = Counter(
    "http_requests_total", "HTTP-запити", ["dc", "service", "route", "method", "code"])
http_request_seconds = Histogram(
    "http_request_seconds", "Час обробки HTTP", ["dc", "service", "route", "method"], buckets=BUCKETS)
http_request_bytes = Histogram(
    "http_request_bytes", "Розмір тіла запиту", ["dc", "service", "route", "format"], buckets=BYTES_BUCKETS)

hold_total = Counter("booking_hold_total", "Результати hold", ["dc", "result"])
hold_seconds = Histogram("booking_hold_seconds", "book_hold з round trip", ["dc", "result"], buckets=BUCKETS)
pay_total = Counter("booking_pay_total", "Результати оплати", ["dc", "result"])
pay_seconds = Histogram("booking_pay_seconds", "Оплата + confirm", ["dc"], buckets=BUCKETS)
confirm_seconds = Histogram("booking_confirm_seconds", "Транзакція confirm", ["dc", "sync"], buckets=BUCKETS)
payment_retries_total = Counter("booking_payment_retries_total", "Ретраї до Payment Mock", ["dc"])
db_pool_in_use = Gauge("booking_db_pool_in_use", "Зайняті з'єднання пулу", ["dc"])
refund_total = Counter("booking_refund_total", "Повернення квитків", ["dc", "result"])
