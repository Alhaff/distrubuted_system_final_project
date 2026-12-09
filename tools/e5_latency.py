#!/usr/bin/env python3
"""Зведення частини latency E5: tools/e5_latency.py results/E5/latency

Для кожного режиму sync-<on|off>-fs<0|1>/runN: p50 і p99 тривалості hold (201) і pay (усі 2xx) з k6.csv.gz
окремо для тегу region=local|foreign, частка 5xx, booking_confirm_seconds і projector_lag_seconds з prom.jsonl
(медіана значень за прогін). Підсумок: медіана повторів.
"""
import csv
import gzip
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def run_stats(d: Path) -> dict:
    lat = defaultdict(list)
    n = err = 0
    pend = None
    with gzip.open(d / "k6.csv.gz", "rt", newline="") as fh:
        for r in csv.DictReader(fh):
            m = r["metric_name"]
            if m == "http_reqs":
                tags = dict(x.split("=", 1) for x in (r.get("extra_tags") or "").split("&") if "=" in x)
                pend = (r["name"], int(r["status"] or 0), tags.get("region"))
                n += 1
                err += pend[1] == 0 or pend[1] >= 500
            elif m == "http_req_duration" and pend and r["name"] == pend[0]:
                name, st, reg = pend
                if (name == "hold" and st == 201) or (name == "pay" and 200 <= st < 300):
                    lat[(name, reg)].append(float(r["metric_value"]))
                pend = None
    res = {"requests": n, "err_pct": round(100 * err / max(1, n), 2)}
    for (name, reg), xs in lat.items():
        res[f"{name}_{reg}_p50_ms"] = round(pct(xs, 0.5))
        res[f"{name}_{reg}_p99_ms"] = round(pct(xs, 0.99))
        res[f"{name}_{reg}_n"] = len(xs)
    names = ["projector_lag_p50_s", "projector_lag_p95_s", "confirm_p50_s", "confirm_p99_s", "pg_repl_lag_max_s"]
    pf = d / "prom.jsonl"
    if pf.exists():
        for nm, line in zip(names, pf.read_text().splitlines()):
            try:
                vals = [float(v) for s in json.loads(line)["data"]["result"] for _, v in s["values"] if v not in ("NaN", "+Inf")]
            except (ValueError, KeyError):
                vals = []
            res[nm] = round(statistics.median(vals), 3) if vals else None
    ck = (d / "checker.txt").read_text() if (d / "checker.txt").exists() else ""
    res["checker_fail"] = ck.count("[FAIL")
    return res


def main():
    root = Path(sys.argv[1])
    modes = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("sync-"))
    table = {}
    for m in modes:
        runs = [run_stats(r) for r in sorted(m.glob("run*")) if (r / "k6.csv.gz").exists()]
        (m / "runs.json").write_text(json.dumps(runs, ensure_ascii=False, indent=1))
        keys = sorted({k for r in runs for k in r})
        table[m.name] = {k: (statistics.median([r[k] for r in runs if r.get(k) is not None])
                             if any(r.get(k) is not None for r in runs) else None) for k in keys}
        table[m.name]["runs"] = len(runs)
    keys = sorted({k for t in table.values() for k in t})
    print(f"# E5 latency: медіана повторів\n")
    print("| величина | " + " | ".join(table) + " |")
    print("|" + "---|" * (len(table) + 1))
    for k in keys:
        print(f"| {k} | " + " | ".join("-" if table[m].get(k) is None else f"{table[m][k]:g}" for m in table) + " |")
    (root / "summary.json").write_text(json.dumps(table, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
