#!/usr/bin/env python3
"""Обробка одного повтору E6 (experiments/E6.sh) або зведення всіх повторів.

    tools/e6_windows.py <results/E6/<mode>/runN> pg|mongo     windows.md у stdout, windows.json поруч
    tools/e6_windows.py --summary <results/E6/<mode>> pg|mongo

Вхід повтору: k6.csv або k6.csv.gz (k6 --out csv, timeFormat=unix_milli, тег trip у extra_tags), kill_ms,
target ("target <addr> <dc>"), routes.json (router /routes до відмови), failover.log або mongo.log.
Помилка запиту = статус 5xx або 0 (таймаут, з'єднання). Вікна по 10 с відносно kill за моментом СТАРТУ запиту.
pg: рейси шарда, що відмовив = рейси, які router до відмови вів у DC target. Простій за k6 = найбільша
пауза між успішними (201) hold рейсів цього шарда біля kill; first_ok_hold_ms = кінець паузи від kill. mongo: помилки search; час до нового primary з mongo.log.
"""
import csv
import gzip
import json
import re
import statistics
import sys
from pathlib import Path

WIN = 10_000
GROUPS = ("hold", "pay", "search", "seats")


def load_rows(d: Path):
    """Запити як (старт_мс, name, status, trip, тривалість_мс). k6 пише момент завершення запиту, а
    http_req_duration іде в CSV одразу після http_reqs того самого запиту: старт = кінець - тривалість."""
    f = d / "k6.csv"
    op = open if f.exists() else gzip.open
    f = f if f.exists() else d / "k6.csv.gz"
    pend = None
    with op(f, "rt", newline="") as fh:
        for r in csv.DictReader(fh):
            m = r["metric_name"]
            if m == "http_reqs":
                tags = dict(x.split("=", 1) for x in (r.get("extra_tags") or "").split("&") if "=" in x)
                pend = (int(r["timestamp"]), r["name"], int(r["status"] or 0), tags.get("trip"))
            elif m == "http_req_duration" and pend and r["name"] == pend[1]:
                dur = float(r["metric_value"])
                yield int(pend[0] - dur), pend[1], pend[2], pend[3], dur
                pend = None


def ms_from(log: str, pattern: str):
    m = re.search(pattern + r"[^0-9]*([0-9]+) мс", log)
    return int(m.group(1)) if m else None


def one(d: Path, mode: str) -> dict:
    kill = int((d / "kill_ms").read_text())
    _, addr, tdc = (d / "target").read_text().split()
    routes = json.loads((d / "routes.json").read_text())["routes"]
    # рейси шарда: за groupid Citus (trip_groups.json, groupid при failover не змінюється). Без файлу запасний
    # варіант: рейси, які router вів у DC target (хибний, якщо primary обох шардів в одному DC)
    gf = next((p for p in (d / "trip_groups.json", d.parent / "trip_groups.json") if p.exists()), None)
    if mode == "pg" and gf:
        shard = int((d.parent / "shard").read_text()) if (d.parent / "shard").exists() else 1
        shard_trips = {t for t, g in json.loads(gf.read_text()).items() if g == shard}
    else:
        shard_trips = {t for t, dc in routes.items() if dc == tdc}
    rows = list(load_rows(d))
    err = lambda s: s == 0 or s >= 500
    res = {"run": d.name, "target": f"{addr} {tdc}", "requests": len(rows),
           "errors": sum(err(r[2]) for r in rows),
           "timeouts_30s": sum(r[4] >= 29_000 for r in rows)}
    after = [r for r in rows if r[0] >= kill]
    if mode == "pg":
        sh = [r for r in after if r[3] in shard_trips and r[1] in ("hold", "pay")]
        bad = [t for t, _, s, _, _ in sh if err(s)]
        # stop через ssh займає сотні мс після kill_ms: hold, що стартували в цей проміжок, ще успішні.
        # Простій за k6 = найбільша пауза між успішними (201) hold рейсів шарда за старт у [kill - 5 с, kill + 60 с].
        ok = sorted(t for t, n, s, tr, _ in rows if n == "hold" and s == 201 and tr in shard_trips
                    and kill - 5000 <= t <= kill + 60_000)
        gap = max(((b - a, a, b) for a, b in zip(ok, ok[1:])), default=None)
        res["first_err_ms"] = (min(bad) - kill) if bad else None
        res["hold_gap_ms"] = gap[0] if gap else None
        res["hold_gap_from_ms"] = (gap[1] - kill) if gap else None
        res["first_ok_hold_ms"] = (gap[2] - kill) if gap else None
        res["shard_errors"] = len(bad)
        res["last_shard_error_ms"] = (max(bad) - kill) if bad else None
        log = (d / "failover.log").read_text() if (d / "failover.log").exists() else ""
        res["promote_ms"] = ms_from(log, r"promote \S+ за")
        res["update_node_ms"] = ms_from(log, r"citus_update_node за")
        res["downtime_script_ms"] = ms_from(log, r"ПРОСТІЙ шарда \d+")
        res["rejoin_ms"] = ms_from(log, r"rejoin за")
        res["failover_rc"] = (re.findall(r"rc=(\d+)", log) or [None])[-1]
    else:
        se = [t for t, n, s, _, _ in after if n == "search" and err(s)]
        res["search_errors"] = len(se)
        res["last_search_error_ms"] = (max(se) - kill) if se else None
        log = (d / "mongo.log").read_text() if (d / "mongo.log").exists() else ""
        res["new_primary_ms"] = ms_from(log, r"new primary \S+ за")
        m = re.search(r"після start: (\S+) за ([0-9]+) мс", log)
        res["old_rejoin"] = f"{m.group(1)} {m.group(2)} мс" if m else None
    # prom.jsonl: рядки в порядку запитів E6.sh: 0 projector_errors, 1 projector_lag p95, 2 5xx сервісів, 3 lag PG
    prom = (d / "prom.jsonl").read_text().splitlines() if (d / "prom.jsonl").exists() else []

    def pmax(i):
        try:
            res_ = json.loads(prom[i])["data"]["result"]
        except (IndexError, ValueError, KeyError):
            return None
        v = [float(x) for s in res_ for _, x in s["values"] if x not in ("NaN", "+Inf")]
        return round(max(v), 3) if v else None
    res["projector_errors_rate_max"] = pmax(0)
    res["projector_lag_p95_max_s"] = pmax(1)
    res["pg_replication_lag_max_s"] = pmax(3)
    ck = (d / "checker.txt").read_text() if (d / "checker.txt").exists() else ""
    res["checker_fail"] = ck.count("[FAIL")
    m = re.search(r"квиток з логу k6 відсутній у tickets: (\d+)", ck)
    res["lost_tickets"] = int(m.group(1)) if m else None

    # вікна по 10 с від -30 с
    t0 = min(r[0] for r in rows) if rows else kill
    t1 = max(r[0] for r in rows) if rows else kill
    first = kill - 3 * WIN
    while first - WIN >= t0:
        first -= WIN
    lines = ["| вікно, с | запитів | помилок | " + " | ".join(f"{g} помилок / всього" for g in GROUPS) + " | hold+pay p50 / max, мс |",
             "|---|---|---|" + "---|" * (len(GROUPS) + 1)]
    w = max(first, kill - 3 * WIN)
    while w <= t1:
        wr = [r for r in rows if w <= r[0] < w + WIN]
        cells = []
        for g in GROUPS:
            gr = [r for r in wr if r[1] == g]
            cells.append(f"{sum(err(r[2]) for r in gr)} / {len(gr)}")
        e = sum(err(r[2]) for r in wr)
        hp = sorted(r[4] for r in wr if r[1] in ("hold", "pay"))
        lat = f"{hp[len(hp) // 2]:.0f} / {hp[-1]:.0f}" if hp else "-"
        lines.append(f"| {(w - kill) // 1000:+d}..{(w - kill + WIN) // 1000:+d} | {len(wr)} | {e} ({100 * e / max(1, len(wr)):.1f} %) | "
                     + " | ".join(cells) + f" | {lat} |")
        w += WIN
    res["_table"] = "\n".join(lines)
    return res


def fmt(v):
    return "-" if v is None else str(v)


def main():
    a = sys.argv[1:]
    if a and a[0] == "--summary":
        root, mode = Path(a[1]), a[2]
        runs = [json.loads((p / "windows.json").read_text()) for p in sorted(root.glob("run*")) if (p / "windows.json").exists()]
        if not runs:
            sys.exit("немає windows.json")
        keys = [k for k in runs[0] if not k.startswith("_") and k != "run"]
        print(f"# E6 {mode}: {len(runs)} повторів\n")
        print("| " + " | ".join(["повтор"] + keys) + " |")
        print("|" + "---|" * (len(keys) + 1))
        for r in runs:
            print("| " + " | ".join([r["run"]] + [fmt(r.get(k)) for k in keys]) + " |")
        med = []
        for k in keys:
            vals = [r[k] for r in runs if isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool)]
            med.append(fmt(statistics.median(vals)) if vals else "-")
        print("| медіана | " + " | ".join(med) + " |")
        return
    d, mode = Path(a[0]), a[1]
    r = one(d, mode)
    (d / "windows.json").write_text(json.dumps({k: v for k, v in r.items()}, ensure_ascii=False, indent=1))
    print(f"# {d.name} {mode}: target {r['target']}")
    print(", ".join(f"{k}={fmt(v)}" for k, v in r.items() if not k.startswith("_") and k not in ("run", "target")))
    print()
    print(r["_table"])


if __name__ == "__main__":
    main()
