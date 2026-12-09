#!/usr/bin/env python3
"""E1: зведення прогонів experiments/E1.sh у markdown-таблиці.

    tools/e1_report.py results/E1

regions-точки (scale-*, sat-*): k6.csv.gz (RPS і p95/p99 hold і search за DC входу, коди відповідей),
summary.json (dropped_iterations, queue_wait), stats.csv (CPU контейнерів VM і k6), prom.jsonl
(admission_queue_length). sale-прогони: k6-dc-*.csv.gz, summary-dc-*.json, free.csv (час до 0 FREE).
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
    if x is None:
        return "-"
    return f"{x:.{nd}f}"


def tag(extra, k):
    m = re.search(rf"(?:^|&){k}=([^&]*)", extra or "")
    return m.group(1) if m else ""


def read_k6(paths):
    """Повертає (тривалість с, по DC: {n, codes, hold[], search[]}) з http_req_duration."""
    per = defaultdict(lambda: {"n": 0, "codes": defaultdict(int), "hold": [], "search": []})
    t_min, t_max = None, None
    for p in paths:
        with gzip.open(p, "rt") as f:
            for r in csv.DictReader(f):
                if r["metric_name"] != "http_req_duration" or r["name"] == "setup":
                    continue
                dc = tag(r["extra_tags"], "dc") or "?"
                t = int(r["timestamp"])
                t_min = t if t_min is None else min(t_min, t)
                t_max = t if t_max is None else max(t_max, t)
                s = per[dc]
                s["n"] += 1
                s["codes"][r["status"] or "0"] += 1
                if r["name"] in ("hold", "search"):
                    s[r["name"]].append(float(r["metric_value"]))
    dur = ((t_max - t_min) / 1000) if t_min is not None else 0
    return dur, per


def cpu_stats(path):
    """CPU %: сума контейнерів VM за момент (p95 і max по моментах) і max k6 на клієнті."""
    vm = defaultdict(lambda: defaultdict(float))
    k6 = defaultdict(float)
    if not path.exists():
        return {}, None
    for line in path.read_text().splitlines():
        parts = line.split(",")
        if len(parts) < 3:
            continue
        ts, name, cpu = parts[0], parts[1], parts[2].rstrip("%")
        try:
            c = float(cpu)
        except ValueError:
            continue
        m = re.match(r"(dc-[a-z])_", name)
        if m:
            vm[m.group(1)][ts] += c
        elif "k6" in name:
            k6[ts] += c
    out = {dc: (pct(list(v.values()), 95), max(v.values())) for dc, v in vm.items()}
    return out, (max(k6.values()) if k6 else None)


def prom_max(path, idx):
    """max значення idx-го запиту prom.jsonl за кожним dc."""
    if not path.exists():
        return {}
    lines = path.read_text().splitlines()
    if idx >= len(lines):
        return {}
    try:
        res = json.loads(lines[idx])["data"]["result"]
    except (ValueError, KeyError):
        return {}
    out = {}
    for s in res:
        vals = [float(v) for _, v in s["values"] if v not in ("NaN", "+Inf")]
        if vals:
            out[s["metric"].get("dc", "?")] = max(vals)
    return out


def summary_metric(path, name, field):
    try:
        return json.loads(path.read_text())["metrics"].get(name, {}).get(field)
    except (OSError, ValueError):
        return None


def checker(path):
    if not path.exists():
        return "-"
    t = path.read_text()
    fails = len(re.findall(r"\[FAIL", t))
    return str(fails) if "[OK" in t or fails else "?"


def regions_point(d):
    dur, per = read_k6([d / "k6.csv.gz"])
    cpu, k6cpu = cpu_stats(d / "stats.csv")
    qlen = prom_max(d / "prom.jsonl", 2)
    s = d / "summary.json"
    tot = sum(v["n"] for v in per.values())
    codes = defaultdict(int)
    for v in per.values():
        for c, n in v["codes"].items():
            codes[c] += n
    err = sum(n for c, n in codes.items() if c.startswith("5") or c == "0")
    rows = []
    for dc in sorted(per):
        v = per[dc]
        rows.append(f"{dc} {v['n'] / dur:.0f} RPS, hold p95/p99 {fmt(pct(v['hold'], 95))}/{fmt(pct(v['hold'], 99))} мс, "
                    f"search p95 {fmt(pct(v['search'], 95))} мс")
    return {
        "rps": tot / dur if dur else 0,
        "err_pct": 100 * err / tot if tot else 0,
        "c409": codes.get("409", 0), "c429": codes.get("429", 0),
        "hold95": pct([x for v in per.values() for x in v["hold"]], 95),
        "hold99": pct([x for v in per.values() for x in v["hold"]], 99),
        "search95": pct([x for v in per.values() for x in v["search"]], 95),
        "dropped": summary_metric(s, "dropped_iterations", "count") or 0,
        "holds_s": summary_metric(s, "holds_created", "rate"), "tickets_s": summary_metric(s, "tickets_issued", "rate"),
        "qwait95": summary_metric(s, "queue_wait", "p(95)"),
        "qlen": max(qlen.values()) if qlen else None,
        "cpu": " ".join(f"{dc} {fmt(p95)}/{fmt(mx)}" for dc, (p95, mx) in sorted(cpu.items())),
        "k6cpu": k6cpu, "per_dc": "; ".join(rows), "checker": checker(d / "checker.txt"),
    }


def sale_run(d):
    dur, per = read_k6(sorted(d.glob("k6-dc-*.csv.gz")))
    start = int((d / "start_ms").read_text()) if (d / "start_ms").exists() else None
    sold_out, free_end, total = None, None, None
    if (d / "free.csv").exists():
        for line in (d / "free.csv").read_text().splitlines():
            p = line.split(",")
            if len(p) < 4 or not p[1]:
                continue
            free_end = int(p[1])
            total = total or (int(p[1]) + int(p[2] or 0) + int(p[3] or 0))
            if sold_out is None and start and free_end <= 0.01 * total:
                sold_out = (int(p[0]) - start) / 1000
    qwait = {}
    gave = {}
    for f in sorted(d.glob("summary-dc-*.json")):
        dc = f.stem.replace("summary-", "")
        qwait[dc] = summary_metric(f, "queue_wait", "p(95)")
        gave[dc] = summary_metric(f, "admission_rejected", "count") or 0
    qlen = prom_max(d / "prom.jsonl", 2)
    tot = sum(v["n"] for v in per.values())
    codes = defaultdict(int)
    for v in per.values():
        for c, n in v["codes"].items():
            codes[c] += n
    err = sum(n for c, n in codes.items() if c.startswith("5") or c == "0")
    holds = [x for v in per.values() for x in v["hold"]]
    cpu, k6cpu = cpu_stats(d / "stats.csv")
    return {
        "sold_out": sold_out, "free_end": free_end, "requests": tot, "err_pct": 100 * err / tot if tot else 0,
        "c409": codes.get("409", 0), "hold95": pct(holds, 95), "hold99": pct(holds, 99),
        "qwait": " ".join(f"{dc} {fmt(v / 1000 if v else None, 1)}" for dc, v in qwait.items()),
        "rejected": sum(gave.values()),
        "qlen": " ".join(f"{dc} {fmt(v)}" for dc, v in sorted(qlen.items())),
        "cpu": " ".join(f"{dc} {fmt(p95)}/{fmt(mx)}" for dc, (p95, mx) in sorted(cpu.items())),
        "k6cpu": k6cpu, "checker": checker(d / "checker_fixed.txt") if (d / "checker_fixed.txt").exists() else checker(d / "checker.txt"),
    }


def main(root):
    root = Path(root)
    print("# E1: зведення прогонів\n")
    print("CPU: сума контейнерів VM, % одного ядра (2 vCPU = 200 %), p95/max за прогін. 409 не відмова.\n")
    print("## Регіони (regions.js)\n")
    print("| частина | точка | RPS | hold 201/с | квитків/с | помилки 5xx, % | 409 | 429 | hold p95 / p99, мс | search p95, мс | dropped | "
          "queue_wait p95, с | черга max | CPU VM | CPU k6 max | checker FAIL |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    details = []
    groups = defaultdict(list)
    for part in sorted(root.glob("scale-*")) + sorted(root.glob("sat-*")):
        for d in sorted(part.iterdir(), key=lambda p: (int(re.search(r"r(\d+)", p.name).group(1)), p.name)):
            if not (d / "k6.csv.gz").exists():
                continue
            r = regions_point(d)
            print(f"| {part.name} | {d.name} | {r['rps']:.0f} | {fmt(r['holds_s'], 1)} | {fmt(r['tickets_s'], 1)} | {r['err_pct']:.2f} | {r['c409']} | {r['c429']} | "
                  f"{fmt(r['hold95'])} / {fmt(r['hold99'])} | {fmt(r['search95'])} | {r['dropped']} | "
                  f"{fmt(r['qwait95'] / 1000 if r['qwait95'] else None, 1)} | {fmt(r['qlen'])} | {r['cpu']} | "
                  f"{fmt(r['k6cpu'])} | {r['checker']} |")
            details.append(f"- {part.name}/{d.name}: {r['per_dc']}")
            groups[(re.sub(r"-rep\d+$", "", part.name), d.name)].append(r)
    md = lambda rs, k: statistics.median([x[k] for x in rs if x[k] is not None]) if any(x[k] is not None for x in rs) else None
    print("\n### Медіани повторів\n")
    print("| частина | точка | прогонів | RPS | hold 201/с | квитків/с | 5xx, % | hold p95 / p99, мс | dropped |")
    print("|---|---|---|---|---|---|---|---|---|")
    for (pn, dn), rs in sorted(groups.items(), key=lambda x: (x[0][0], int(re.search(r"r(\d+)", x[0][1]).group(1)), x[0][1])):
        print(f"| {pn} | {dn} | {len(rs)} | {fmt(md(rs, 'rps'))} | {fmt(md(rs, 'holds_s'), 1)} | {fmt(md(rs, 'tickets_s'), 1)} | "
              f"{fmt(md(rs, 'err_pct'), 2)} | {fmt(md(rs, 'hold95'))} / {fmt(md(rs, 'hold99'))} | {fmt(md(rs, 'dropped'))} |")
    print("\nЗа DC входу:\n")
    print("\n".join(details))
    print("\n## Відкриття продажу (open_sale.js, 3 k6)\n")
    print("| режим | прогін | до 1 % FREE, с | FREE в кінці | запитів | помилки 5xx, % | 409 | hold p95 / p99, мс | "
          "queue_wait p95 за DC, с | відмов черги | черга max за DC | CPU VM | CPU k6 max | checker FAIL |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    sgroups = defaultdict(list)
    for part in sorted(root.glob("sale-*")):
        for d in sorted(part.glob("run*")):
            r = sale_run(d)
            sgroups[re.sub(r"-rep\d+$", "", part.name)].append(r)
            print(f"| {part.name} | {d.name} | {fmt(r['sold_out'], 1)} | {r['free_end']} | {r['requests']} | "
                  f"{r['err_pct']:.2f} | {r['c409']} | {fmt(r['hold95'])} / {fmt(r['hold99'])} | {r['qwait']} | "
                  f"{r['rejected']} | {r['qlen']} | {r['cpu']} | {fmt(r['k6cpu'])} | {r['checker']} |")
    sale_medians(sgroups)


def sale_medians(sgroups):
    md = lambda rs, k: statistics.median([x[k] for x in rs if x[k] is not None]) if any(x[k] is not None for x in rs) else None
    print("\n### Медіани відкриття продажу\n")
    print("| режим | прогонів | до 1 % FREE, с | 409 | hold p95 / p99, мс | 5xx, % |")
    print("|---|---|---|---|---|---|")
    for k, rs in sorted(sgroups.items()):
        print(f"| {k} | {len(rs)} | {fmt(md(rs, 'sold_out'), 1)} | {fmt(md(rs, 'c409'))} | {fmt(md(rs, 'hold95'))} / {fmt(md(rs, 'hold99'))} | {fmt(md(rs, 'err_pct'), 2)} |")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results/E1")
