#!/usr/bin/env python3
"""Генерує infra/grafana/dashboards/uz.json (S11). Результат у git, Grafana бере його через provisioning.

Мінімум з contracts/observability.md: RPS за dc і route, p95 / p99 http_request_seconds, помилки за кодом,
admission_queue_length, pg_replication_lag, projector_lag_seconds p95, booking_hold_total за result.
Плюс CPU і пам'ять контейнерів за DC (prometheus-podman-exporter, роль hostmon), стан targets і Mongo.
Анотації з тегом chaos ставить tools/chaos.sh.

    python3 infra/grafana/gen_dashboard.py
"""
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent / "dashboards" / "uz.json"
DS = {"type": "prometheus", "uid": "prom"}
EDGE = 'job=~"booking|search|admission",dc=~"$dc"'
RI = "$__rate_interval"

panels: list[dict] = []
_id = 0
_y = 0


def row(title: str) -> None:
    global _id, _y
    _id += 1
    panels.append({"type": "row", "id": _id, "title": title, "collapsed": False,
                   "gridPos": {"h": 1, "w": 24, "x": 0, "y": _y}, "panels": []})
    _y += 1


_x = 0


def ts(title: str, targets: list[tuple[str, str]], unit: str = "short", w: int = 12, h: int = 8,
       stack: bool = False, desc: str = "") -> None:
    """targets: [(expr, legendFormat)]"""
    global _id, _x, _y
    _id += 1
    if _x + w > 24:
        _x, _y = 0, _y + h
    panels.append({
        "type": "timeseries", "id": _id, "title": title, "description": desc, "datasource": DS,
        "gridPos": {"h": h, "w": w, "x": _x, "y": _y},
        "fieldConfig": {"defaults": {"unit": unit, "custom": {
            "lineWidth": 1, "fillOpacity": 10 if stack else 0, "showPoints": "never", "spanNulls": False,
            "stacking": {"mode": "normal" if stack else "none", "group": "A"}}}, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "right", "calcs": ["mean", "max"]},
                    "tooltip": {"mode": "multi", "sort": "desc"}},
        "targets": [{"datasource": DS, "expr": e, "legendFormat": l, "refId": chr(65 + i)}
                    for i, (e, l) in enumerate(targets)],
    })
    _x += w
    if _x >= 24:
        _x, _y = 0, _y + h


def newrow(title: str) -> None:
    global _x, _y
    if _x:
        _x, _y = 0, _y + 8
    row(title)


newrow("Навантаження")
ts("RPS за DC (Booking, Search, Admission)",
   [(f"sum by (dc) (rate(http_requests_total{{{EDGE}}}[{RI}]))", "{{dc}}")], "reqps",
   desc="Запити, оброблені сервісами DC (у т.ч. переслані router-ом з інших DC). Search: лише search-api-1.")
ts("RPS за DC і route",
   [(f"sum by (dc, route) (rate(http_requests_total{{{EDGE}}}[{RI}])) > 0", "{{dc}} {{route}}")], "reqps")
ts("Помилки за кодом (409, 410, 429, 5xx)",
   [(f'sum by (dc, code) (rate(http_requests_total{{{EDGE},code=~"409|410|429|5.."}}[{RI}])) > 0',
     "{{dc}} {{code}}")], "reqps",
   desc="429 від limit_req nginx сюди не потрапляє (лише в лозі nginx).")
ts("Latency p95 / p99 (http_request_seconds)",
   [(f"histogram_quantile(0.95, sum by (dc, le) (rate(http_request_seconds_bucket{{{EDGE}}}[{RI}])))",
     "p95 {{dc}}"),
    (f"histogram_quantile(0.99, sum by (dc, le) (rate(http_request_seconds_bucket{{{EDGE}}}[{RI}])))",
     "p99 {{dc}}")], "s")
ts("booking_hold_total за result",
   [(f'sum by (dc, result) (rate(booking_hold_total{{dc=~"$dc"}}[{RI}]))', "{{dc}} {{result}}")], "ops",
   stack=True)
ts("booking_pay_total за result",
   [(f'sum by (dc, result) (rate(booking_pay_total{{dc=~"$dc"}}[{RI}]))', "{{dc}} {{result}}")], "ops",
   stack=True)
ts("Latency p95 за route (Booking API)",
   [(f'histogram_quantile(0.95, sum by (dc, route, le) (rate(http_request_seconds_bucket{{job="booking",dc=~"$dc"}}[{RI}])))',
     "{{dc}} {{route}}")], "s")
ts("Доступні targets за DC",
   [('sum by (dc) (up{dc=~"$dc"})', "up {{dc}}"),
    ('count by (dc) (up{dc=~"$dc"} == 0)', "down {{dc}}")], "short",
   desc="Падіння DC (tools/chaos.sh dc-down) видно як down > 0.")

newrow("Черга і події")
ts("admission_queue_length",
   [('sum by (dc) (admission_queue_length{dc=~"$dc"})', "{{dc}}")], "short", w=8)
ts("projector_lag_seconds p95",
   [(f"histogram_quantile(0.95, sum by (dc, le) (rate(projector_lag_seconds_bucket[{RI}])))", "p95 {{dc}}")],
   "s", w=8)
ts("relay_outbox_backlog і consumer lag",
   [("sum by (dc) (relay_outbox_backlog)", "outbox {{dc}}"),
    ("sum by (dc) (projector_consumer_lag)", "consumer lag {{dc}}")], "short", w=8)

newrow("Бази даних")
ts("pg_replication_lag (standby)",
   [('pg_replication_lag_seconds{pg_role=~".*standby"}', "{{dc}} {{pg_role}}")], "s", w=8,
   desc="postgres_exporter: pg_replication_lag_seconds (у контракті pg_replication_lag).")
ts("PG доступність (pg_up) і з'єднання",
   [("pg_up", "up {{dc}} {{pg_role}}"),
    ('sum by (dc, pg_role) (pg_stat_activity_count{state="active"})', "active {{dc}} {{pg_role}}")],
   "short", w=8)
ts("Mongo rs0: стан членів і лаг secondary",
   [("max by (dc) (mongodb_myState)", "state {{dc}} (1 PRIMARY, 2 SECONDARY)"),
    ('max by (member_idx) ((max by (dc) (mongodb_members_optimeDate) - on (dc) group_right '
     'mongodb_members_optimeDate{member_state="SECONDARY"}) / 1000)', "lag {{member_idx}}")],
   "short", w=8)

newrow("Ресурси контейнерів (podman exporter)")
ts("CPU контейнерів за DC (ядра)",
   [(f'sum by (dc) (rate(podman_container_cpu_seconds_total{{dc=~"$dc"}}[{RI}]))', "{{dc}}")], "short",
   stack=True)
ts("Пам'ять контейнерів за DC",
   [('sum by (dc) (podman_container_mem_usage_bytes{dc=~"$dc"})', "{{dc}}")], "bytes", stack=True)
ts("Top 10 контейнерів за CPU",
   [(f'topk(10, rate(podman_container_cpu_seconds_total{{dc=~"$dc"}}[{RI}]))', "{{name}}")], "short")
ts("Top 10 контейнерів за пам'яттю",
   [('topk(10, podman_container_mem_usage_bytes{dc=~"$dc"})', "{{name}}")], "bytes")

dash = {
    "uid": "uz-main", "title": "UZ Booking", "tags": ["uz"], "timezone": "browser",
    "schemaVersion": 41, "version": 1, "editable": True, "refresh": "10s",
    "time": {"from": "now-30m", "to": "now"},
    "templating": {"list": [{
        "name": "dc", "label": "DC", "type": "query", "datasource": DS,
        "query": {"query": "label_values(http_requests_total, dc)", "refId": "dc"},
        "definition": "label_values(http_requests_total, dc)",
        "includeAll": True, "multi": True, "allValue": ".*", "refresh": 2,
        "current": {"text": "All", "value": "$__all"}}]},
    "annotations": {"list": [
        {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True,
         "hide": True, "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
        {"datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "iconColor": "red",
         "name": "chaos", "target": {"type": "tags", "tags": ["chaos"], "matchAny": True, "limit": 200}}]},
    "panels": panels,
}
OUT.parent.mkdir(exist_ok=True)
OUT.write_text(json.dumps(dash, ensure_ascii=False, indent=1) + "\n")
print(f"{OUT}: {len(panels)} панелей")
