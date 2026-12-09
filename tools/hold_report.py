#!/usr/bin/env python3
"""E3, E4: зведення прогонів load/hold.js (experiments/hold_lib.sh run_hold).

    tools/hold_report.py results/E3|results/E4

Для кожної точки (<варіант>/runN): hold/с (201 і всі відповіді), частка 409, p50 / p95 / p99 hold, 5xx,
dropped_iterations, дублі (dups.txt), CPU контейнерів (середнє і max за прогін, % одного ядра), приріст
n_tup_upd seat_inventory* на кожному worker (workers.txt). Для ramp: найбільша пропускна здатність за 10 с
(усі відповіді hold/с) і p99 у цьому вікні.
"""
import csv
import gzip
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def fmt(x, nd=0):
    return "-" if x is None else f"{x:.{nd}f}"


def k6(d):
    durs, codes, per_s = [], defaultdict(int), defaultdict(list)
    with gzip.open(d / "k6.csv.gz", "rt") as f:
        for r in csv.DictReader(f):
            if r["metric_name"] != "http_req_duration" or r["name"] != "hold":
                continue
            v = float(r["metric_value"])
            durs.append(v)
            codes[r["status"] or "0"] += 1
            per_s[int(r["timestamp"]) // 1000].append(v)
    secs = sorted(per_s)
    best = (0, None)
    for i in range(len(secs)):
        win = [x for s in secs[i:i + 10] if s - secs[i] < 10 for x in per_s[s]]
        if len(win) / 10 > best[0]:
            best = (len(win) / 10, pct(win, 99))
    dur = (secs[-1] - secs[0] + 1) if secs else 1
    return durs, codes, dur, best


def cpu(d):
    groups = defaultdict(lambda: defaultdict(float))
    p = d / "stats.csv"
    if not p.exists():
        return {}
    for line in p.read_text().splitlines():
        parts = line.split(",")
        if len(parts) < 3:
            continue
        try:
            c = float(parts[2].rstrip("%"))
        except ValueError:
            continue
        name = parts[1]
        m = re.match(r"(dc-[a-z])_([a-z-]+?)(?:-\d)?_\d+$", name)
        g = f"{m.group(1)} {m.group(2)}" if m else name
        if any(x in g for x in ("shard-primary", "mongo", "booking-api", "coord", "shard-standby")):
            groups[g][parts[0]] += c
    return {g: (statistics.mean(v.values()), max(v.values())) for g, v in groups.items()}


def workers(d):
    p = d / "workers.txt"
    if not p.exists():
        return ""
    t = p.read_text().splitlines()
    parse = lambda s: {x.split()[0]: (int(x.split()[1]), int(x.split()[2])) for x in s.split(":", 1)[1].split(";") if x.strip()}
    a, b = parse(t[0]), parse(t[1])
    out = []
    for w in sorted(b):
        da, db = b[w][0] - a.get(w, (0, 0))[0], b[w][1] - a.get(w, (0, 0))[1]
        out.append(f"{w} {da}+{db}")
    return " ".join(out)


def point(d):
    s = json.loads((d / "summary.json").read_text())["metrics"] if (d / "summary.json").exists() else {}
    durs, codes, dur, best = k6(d)
    n = sum(codes.values())
    dups = re.search(r"dups=(\d+)", (d / "dups.txt").read_text()) if (d / "dups.txt").exists() else None
    err = sum(c for k, c in codes.items() if k.startswith("5") or k == "0")
    return {
        "ok_s": codes.get("201", 0) / dur, "all_s": n / dur, "c409": 100 * codes.get("409", 0) / n if n else 0,
        "p50": pct(durs, 50), "p95": pct(durs, 95), "p99": pct(durs, 99), "err": err,
        "dropped": s.get("dropped_iterations", {}).get("count", 0), "dups": dups.group(1) if dups else "-",
        "best": best, "cpu": cpu(d), "workers": workers(d),
    }


def main(root):
    root = Path(root)
    print(f"# {root.name}: зведення прогонів hold.js\n")
    print("CPU: % одного ядра, середнє / max за прогін. workers: приріст n_tup_upd seat_inventory + seat_inventory_tw.\n")
    print("| варіант | прогін | 201/с | усі/с | 409, % | p50 / p95 / p99, мс | 5xx | dropped | дублі | max за 10 с, /с (p99, мс) | workers | CPU |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for v in sorted(p for p in root.iterdir() if p.is_dir()):
        rs = []
        for d in sorted(v.glob("run*")):
            if not (d / "k6.csv.gz").exists():
                continue
            r = point(d)
            rs.append(r)
            c = " ".join(f"{g} {fmt(a)}/{fmt(m)}" for g, (a, m) in sorted(r["cpu"].items()))
            print(f"| {v.name} | {d.name} | {r['ok_s']:.0f} | {r['all_s']:.0f} | {r['c409']:.1f} | "
                  f"{fmt(r['p50'])} / {fmt(r['p95'])} / {fmt(r['p99'])} | {r['err']} | {r['dropped']} | {r['dups']} | "
                  f"{r['best'][0]:.0f} ({fmt(r['best'][1])}) | {r['workers']} | {c} |")
        if len(rs) > 1:
            md = lambda k: statistics.median([x[k] for x in rs if x[k] is not None])
            print(f"| {v.name} | **медіана {len(rs)}** | {md('ok_s'):.0f} | {md('all_s'):.0f} | {md('c409'):.1f} | "
                  f"{fmt(md('p50'))} / {fmt(md('p95'))} / {fmt(md('p99'))} | {md('err'):.0f} | {md('dropped'):.0f} | "
                  f"{sum(int(x['dups']) for x in rs if x['dups'] != '-')} | "
                  f"{statistics.median([x['best'][0] for x in rs]):.0f} ({fmt(statistics.median([x['best'][1] for x in rs if x['best'][1] is not None]))}) | | |")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results/E4")
