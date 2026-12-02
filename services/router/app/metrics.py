"""Метрики Router (S10). Мітка dc = DC цього router-а, target_dc = DC primary шарда."""
import os

from prometheus_client import Counter, Gauge, Histogram

DC = os.environ.get("DC_NAME", "local")
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5)

refresh_total = Counter("router_refresh_total", "Цикли оновлення таблиці", ["dc", "result"])
refresh_seconds = Histogram("router_refresh_seconds", "Один цикл оновлення", ["dc"], buckets=BUCKETS)
map_changes_total = Counter("router_map_changes_total", "Скільки разів переписано файли для nginx (= reload)", ["dc"])
trips = Gauge("router_trips", "Рейсів у таблиці за DC primary шарда", ["dc", "target_dc"])
unknown_nodes = Gauge("router_unknown_nodes", "Вузли Citus, яких немає серед DC_*_ADDR", ["dc"])
last_change = Gauge("router_last_change_timestamp_seconds", "Час останньої зміни таблиці", ["dc"])

for r in ("ok", "error"):
    refresh_total.labels(DC, r)
map_changes_total.labels(DC)
