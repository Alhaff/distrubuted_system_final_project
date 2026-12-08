#!/usr/bin/env python3
"""Обробка одного повтору E7 (experiments/E7.sh) або зведення всіх повторів.

    tools/e7_windows.py <results/E7/<dc>/runN>     windows.md у stdout, windows.json поруч
    tools/e7_windows.py --summary <results/E7/<dc>>

Вхід повтору: k6.csv або k6.csv.gz (k6 --out csv, timeFormat=unix_milli, теги trip і region), part_ms,
events (кроки оператора з start_ms і dur_ms, heal, full_state, lost_shard), trip_groups.json у теці DC
(рейс -> groupid Citus), checker.txt. Момент запиту = старт (кінець мінус тривалість). Помилка = 5xx або 0.
Простій шарда = найбільша пауза між успішними (201) hold його рейсів у [розділ - 5 с, heal + 90 с].
"""
import csv
import gzip
import json
import re
import statistics
import sys
from pathlib import Path

WIN = 10_000


def load_rows(d: Path):
    """(старт_мс, name, status, trip, тривалість_мс, region DC користувача)."""
    f = d / "k6.csv"
    op = open if f.exists() else gzip.open
    f = f if f.exists() else d / "k6.csv.gz"
    pend = None
    with op(f, "rt", newline="") as fh:
        for r in csv.DictReader(fh):
            m = r["metric_name"]
            if m == "http_reqs":
                tags = dict(x.split("=", 1) for x in (r.get("extra_tags") or "").split("&") if "=" in x)
                pend = (int(r["timestamp"]), r["name"], int(r["status"] or 0), tags.get("trip"),
                        r.get("scenario", "").replace("region_", "").replace("_", "-"))
            elif m == "http_req_duration" and pend and r["name"] == pend[1]:
                dur = float(r["metric_value"])
                yield int(pend[0] - dur), pend[1], pend[2], pend[3], dur, pend[4]
                pend = None


def events(d: Path) -> dict:
    ev = {}
    for line in (d / "events").read_text().splitlines():
        parts = line.split()
        if not parts:
            continue
        kv = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        ev[parts[0]] = kv if kv else (parts[1] if len(parts) > 1 else "")
    return ev


def err(s):
    return s == 0 or s >= 500


def one(d: Path) -> dict:
    part = int((d / "part_ms").read_text())
    ev = events(d)
    groups = json.loads((d.parent / "trip_groups.json").read_text())
    lost = int(ev.get("lost_shard", "0") or 0)
    heal = int(ev["heal"]["at_ms"]) if isinstance(ev.get("heal"), dict) else None
    full = int(ev["full_state"]["at_ms"]) if isinstance(ev.get("full_state"), dict) else None
    rows = list(load_rows(d))
    res = {"run": d.name, "lost_shard": lost, "requests": len(rows), "errors": sum(err(r[2]) for r in rows)}
    for k in ("sync_off", "failover", "rejoin", "sync_on"):
        e = ev.get(k)
        if isinstance(e, dict):
            res[f"{k}_start_s"] = round((int(e["start_ms"]) - part) / 1000, 1)
            res[f"{k}_dur_s"] = round(int(e["dur_ms"]) / 1000, 1)
            res[f"{k}_rc"] = int(e["rc"])
    res["heal_s"] = round((heal - part) / 1000, 1) if heal else None
    res["full_state_s"] = round((full - part) / 1000, 1) if full else None
    end = (heal or part + 150_000) + 90_000
    shards = sorted(set(groups.values()))
    for g in shards:
        ok = sorted(t for t, n, s, tr, _, _ in rows if n == "hold" and s == 201 and groups.get(tr) == g and part - 5000 <= t <= end)
        # кінець вікна теж межа: шард, що не ожив до кінця вікна, має паузу до кінця вікна
        pts = ok + [end] if ok and ok[-1] < end else ok
        gap = max(((b - a, a, b) for a, b in zip(pts, pts[1:])), default=None)
        res[f"shard{g}_hold_gap_s"] = round(gap[0] / 1000, 1) if gap else None
        res[f"shard{g}_gap_from_s"] = round((gap[1] - part) / 1000, 1) if gap else None
        res[f"shard{g}_gap_to_s"] = round((gap[2] - part) / 1000, 1) if gap else None
    hl = (heal or part + 150_000) - part
    inpart = [r for r in rows if part <= r[0] < part + hl]
    before = [r for r in rows if part - hl <= r[0] < part]
    for reg in sorted({r[5] for r in rows if r[5]}):
        rr = [r for r in inpart if r[5] == reg]
        res[f"{reg}_err_pct_partition"] = round(100 * sum(err(r[2]) for r in rr) / max(1, len(rr)), 1)
        # запити до недосяжного edge висять до тайм-ауту k6, нові не стартують: частка помилок мала, тому
        # головне число = успішні запити регіону за розділ відносно такого самого проміжку перед ним
        okp = sum(not err(r[2]) for r in rr)
        okb = sum(not err(r[2]) for r in before if r[5] == reg)
        res[f"{reg}_ok_vs_before_pct"] = round(100 * okp / max(1, okb), 1)
    qj = [r for r in inpart if r[1] == "queue_join"]
    res["queue_join_err_pct_partition"] = round(100 * sum(err(r[2]) for r in qj) / max(1, len(qj)), 1)
    se = [r for r in inpart if r[1] == "search"]
    res["search_err_pct_partition"] = round(100 * sum(err(r[2]) for r in se) / max(1, len(se)), 1)
    ck = (d / "checker.txt").read_text() if (d / "checker.txt").exists() else ""
    res["checker_fail"] = ck.count("[FAIL")
    m = re.search(r"квиток з логу k6 відсутній у tickets: (\d+)", ck)
    res["lost_tickets"] = int(m.group(1)) if m else None

    regs = sorted({r[5] for r in rows if r[5]})
    head = ["вікно, с", "запитів"] + [f"hold шард {g} ok / помилок" for g in shards] + \
        [f"{reg}: помилок, %" for reg in regs] + ["queue_join помилок"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    t0 = min(r[0] for r in rows)
    w = part - 3 * WIN
    while w - WIN >= t0 and w > part - 3 * WIN:
        w -= WIN
    t1 = max(r[0] for r in rows)
    while w <= t1:
        wr = [r for r in rows if w <= r[0] < w + WIN]
        cells = [f"{(w - part) // 1000:+d}..{(w - part + WIN) // 1000:+d}", str(len(wr))]
        for g in shards:
            h = [r for r in wr if r[1] == "hold" and groups.get(r[3]) == g]
            cells.append(f"{sum(r[2] == 201 for r in h)} / {sum(err(r[2]) for r in h)}")
        for reg in regs:
            rr = [r for r in wr if r[5] == reg]
            cells.append(f"{100 * sum(err(r[2]) for r in rr) / max(1, len(rr)):.0f}")
        cells.append(str(sum(err(r[2]) for r in wr if r[1] == "queue_join")))
        lines.append("| " + " | ".join(cells) + " |")
        w += WIN
    res["_table"] = "\n".join(lines)
    return res


def fmt(v):
    return "-" if v is None else str(v)


def main():
    a = sys.argv[1:]
    if a and a[0] == "--summary":
        root = Path(a[1])
        runs = [json.loads((p / "windows.json").read_text()) for p in sorted(root.glob("run*")) if (p / "windows.json").exists()]
        if not runs:
            sys.exit("немає windows.json")
        keys = [k for k in runs[0] if not k.startswith("_") and k != "run"]
        print(f"# E7 {root.name}: {len(runs)} повторів\n")
        print("| величина | " + " | ".join(r["run"] for r in runs) + " | медіана |")
        print("|" + "---|" * (len(runs) + 2))
        for k in keys:
            vals = [r.get(k) for r in runs]
            nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
            print(f"| {k} | " + " | ".join(fmt(v) for v in vals) + f" | {fmt(statistics.median(nums)) if nums else '-'} |")
        return
    d = Path(a[0])
    r = one(d)
    (d / "windows.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
    print(f"# {d.name}: втрачено шард {r['lost_shard']}")
    print(", ".join(f"{k}={fmt(v)}" for k, v in r.items() if not k.startswith("_") and k != "run"))
    print()
    print(r["_table"])


if __name__ == "__main__":
    main()
