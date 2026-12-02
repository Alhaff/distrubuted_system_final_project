"""Метрики Admission (contracts/observability.md)."""
import os

from prometheus_client import Counter, Gauge, Histogram

DC = os.environ.get("DC_NAME", "local")
SERVICE = "admission"
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5)
BYTES_BUCKETS = (64, 128, 256, 512, 1024, 2048, 4096, 16384)

http_requests_total = Counter(
    "http_requests_total", "HTTP-запити", ["dc", "service", "route", "method", "code"])
http_request_seconds = Histogram(
    "http_request_seconds", "Час обробки HTTP", ["dc", "service", "route", "method"], buckets=BUCKETS)
http_request_bytes = Histogram(
    "http_request_bytes", "Розмір тіла запиту", ["dc", "service", "route", "format"], buckets=BYTES_BUCKETS)

queue_length = Gauge("admission_queue_length", "Розмір черги", ["dc", "sale_id"])
admitted_total = Counter("admission_admitted_total", "Допущені користувачі (видані токени)", ["dc", "sale_id"])
check_total = Counter("admission_check_total", "auth_request від nginx", ["dc", "result"])
admit_rate = Gauge("admission_admit_rate", "Поточний ADMIT_RATE з урахуванням QUEUE_MODE", ["dc"])
