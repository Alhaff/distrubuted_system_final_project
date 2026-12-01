"""Метрики Payment Mock (contracts/observability.md)."""
import os

from prometheus_client import Counter, Histogram

DC = os.environ.get("DC_NAME", "local")
SERVICE = "payment"
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5)
BYTES_BUCKETS = (64, 128, 256, 512, 1024, 2048, 4096, 16384)

http_requests_total = Counter(
    "http_requests_total", "HTTP-запити", ["dc", "service", "route", "method", "code"])
http_request_seconds = Histogram(
    "http_request_seconds", "Час обробки HTTP", ["dc", "service", "route", "method"], buckets=BUCKETS)
http_request_bytes = Histogram(
    "http_request_bytes", "Розмір тіла запиту", ["dc", "service", "route", "format"], buckets=BYTES_BUCKETS)

payment_requests_total = Counter(
    "payment_requests_total", "Запити до Payment Mock", ["dc", "result"])
