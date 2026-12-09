#!/usr/bin/env python3
"""E8: вікна прогону за позначками events.txt (experiments/E8.sh).

    tools/e8_windows.py results/E8/run1          таблиця одного повтору
    tools/e8_windows.py --summary results/E8     зведення повторів (медіани)

Вікна за часом старту запиту (k6 CSV пише кінець, віднімаємо тривалість): до (WARM після прогріву 10 с),
join (rebalance), між, drain, після. Для кожного: запитів, 5xx і обриви, 409, hold p50 / p99.
Час join і drain з events.txt, обсяг перенесених даних з join.log (розміщення до і після).
"""
import csv
import gzip
import json
import re
import statistics
import sys
from pathlib import Path

WINDOWS = [("до", "k6_start", "join_start", 10000), ("join", "join_start", "join_end", 0),
           ("між", "join_end", "drain_start", 0), ("drain", "drain_start", "drain_end", 0),
           ("після", "drain_end", "k6_stop", 0)]


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def events(d):
    ev = {}
    for line in (d / "events.txt").read_text().splitlines():
        k, _, v = line.partition(" ")
        ev[k] = v
    return ev


def moved(d):
    """Розміщення до і після join: рядки 'host:port  shards=N  SIZE'."""
    t = (d / "join.log").read_text() if (d / "join.log").exists() else ""
    m = re.search(r"після \((\d+) с\)\n(.*)", t, re.S)
    after = m.group(2).strip().splitlines() if m else []
    return (m.group(1) if m else None), "; ".join(x.strip() for x in after if "shards=" in x)


def analyse(d):
    ev = events(d)
    bounds = []
    for name, a, b, skip in WINDOWS:
        if a in ev and b in ev:
            bounds.append((name, int(ev[a]) + skip, int(ev[b])))
    stats = {n: {"n": 0, "err": 0, "c409": 0, "hold": []} for n, _, _ in bounds}
    with gzip.open(d / "k6.csv.gz", "rt") as f:
        for r in csv.DictReader(f):
            if r["metric_name"] != "http_req_duration" or r["name"] == "setup":
                continue
            v = float(r["metric_value"])
            t = int(r["timestamp"]) - v
            for n, a, b in bounds:
                if a <= t < b:
                    s = stats[n]
                    s["n"] += 1
                    st = r["status"] or "0"
                    if st.startswith("5") or st == "0":
                        s["err"] += 1
                    if st == "409":
                        s["c409"] += 1
                    if r["name"] == "hold":
                        s["hold"].append(v)
                    break
    res = {"run": d.name}
    for n, a, b in bounds:
        s = stats[n]
        res[n] = {"dur_s": (b - a) / 1000, "n": s["n"], "err": s["err"], "c409": s["c409"],
                  "hold_p50": pct(s["hold"], 50), "hold_p99": pct(s["hold"], 99)}
    res["join_s"] = (int(ev["join_end"]) - int(ev["join_start"])) / 1000 if "join_end" in ev else None
    res["drain_s"] = (int(ev["drain_end"]) - int(ev["drain_start"])) / 1000 if "drain_end" in ev else None
    res["join_rc"], res["drain_rc"] = ev.get("join_rc"), ev.get("drain_rc")
    res["rebalance_s"], res["placements_after"] = moved(d)
    res["routes"] = {k: ev.get(k) for k in ("routes_before", "routes_joined", "routes_after")}
    t = (d / "checker.txt").read_text() if (d / "checker.txt").exists() else ""
    res["checker_fail"] = len(re.findall(r"\[FAIL", t)) if "[OK" in t else None
    return res


def fmt(x, nd=0):
    return "-" if x is None else f"{x:.{nd}f}"


def table(res):
    out = [f"# {res['run']}", "",
           f"join {fmt(res['join_s'], 1)} с (rc {res['join_rc']}, rebalance {res['rebalance_s']} с), "
           f"drain {fmt(res['drain_s'], 1)} с (rc {res['drain_rc']}), checker FAIL {res['checker_fail']}",
           f"розміщення після join: {res['placements_after']}",
           f"routes: {json.dumps(res['routes'], ensure_ascii=False)}", "",
           "| вікно | с | запитів | 5xx і обриви | 409 | hold p50 / p99, мс |", "|---|---|---|---|---|---|"]
    for n, *_ in WINDOWS:
        if n in res:
            w = res[n]
            out.append(f"| {n} | {w['dur_s']:.0f} | {w['n']} | {w['err']} | {w['c409']} | "
                       f"{fmt(w['hold_p50'])} / {fmt(w['hold_p99'])} |")
    return "\n".join(out)


def main(argv):
    if argv[:1] == ["--summary"]:
        root = Path(argv[1])
        runs = [analyse(d) for d in sorted(root.glob("run*")) if (d / "k6.csv.gz").exists()]
        print(f"# E8: {len(runs)} повторів\n")
        for r in runs:
            print(table(r), "\n")
        print("## Медіани\n")
        med = lambda xs: statistics.median([x for x in xs if x is not None]) if any(x is not None for x in xs) else None
        print(f"join {fmt(med([r['join_s'] for r in runs]), 1)} с, drain {fmt(med([r['drain_s'] for r in runs]), 1)} с\n")
        print("| вікно | 5xx і обриви | 409 | hold p50 / p99, мс |\n|---|---|---|---|")
        for n, *_ in WINDOWS:
            ws = [r[n] for r in runs if n in r]
            if ws:
                print(f"| {n} | {fmt(med([w['err'] for w in ws]))} | {fmt(med([w['c409'] for w in ws]))} | "
                      f"{fmt(med([w['hold_p50'] for w in ws]))} / {fmt(med([w['hold_p99'] for w in ws]))} |")
    else:
        print(table(analyse(Path(argv[0]))))


if __name__ == "__main__":
    main(sys.argv[1:])
