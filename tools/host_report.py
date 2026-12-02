#!/usr/bin/env python3
"""Звіти про хост для M3 (S11): results/environment.md і results/network.md.

    python3 tools/host_report.py env deploy/inventory.yml    # make env-report
    python3 tools/host_report.py net deploy/inventory.yml    # make net-report

Кожен учасник запускає на своєму ноутбуці й комітить результат: блок хоста в файлі між мітками
<!-- host:NAME --> і <!-- /host:NAME --> замінюється, блоки інших хостів лишаються.
NAME: DC інвентаря на цьому хості (host = tailscale ip -4 або інша адреса хоста, або локальний інвентар).

env: CPU, RAM, ОС, ядро, podman, podman-compose, образи з deploy/roles/ (локальний id і дата).
net: до кожного іншого хоста інвентаря `tailscale ping -c 10` (медіана, мін., макс., напряму чи DERP);
     до edge кожного DC TCP connect 10 разів (медіана): на одному хості це базова затримка без мережі.
"""
import datetime
import glob
import os
import platform
import re
import shutil
import socket
import statistics
import subprocess
import sys
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCAL = {"host.containers.internal", "127.0.0.1", "localhost"}
N = int(os.environ.get("PINGS", "10"))


def sh(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def my_ips() -> set[str]:
    ips = set(sh("hostname", "-I").split())
    if shutil.which("tailscale"):
        ips |= set(sh("tailscale", "ip", "-4").split())
    return ips


def inventory(path: str) -> list[dict]:
    with open(path) as f:
        return yaml.safe_load(f)["dcs"]


def mine(dcs: list[dict]) -> tuple[list[dict], list[dict]]:
    ips = my_ips()
    me = [d for d in dcs if d["host"] in LOCAL or d["host"] in ips]
    return me, [d for d in dcs if d not in me]


def write_block(path: str, name: str, title: str, body: str) -> None:
    head = f"# {title}\n\nБлок кожного хоста пише `tools/host_report.py` на цьому хості (S11).\n"
    text = open(path).read() if os.path.exists(path) else head
    block = f"<!-- host:{name} -->\n{body.rstrip()}\n<!-- /host:{name} -->"
    pat = re.compile(rf"<!-- host:{re.escape(name)} -->.*?<!-- /host:{re.escape(name)} -->", re.S)
    text = pat.sub(lambda _: block, text) if pat.search(text) else text.rstrip() + "\n\n" + block + "\n"
    with open(path, "w") as f:
        f.write(text)
    print(f"{path}: блок {name}")


def env_body(name: str, inv: str) -> str:
    cpu = re.search(r"Model name:\s*(.+)", sh("lscpu"))
    mem = int(open("/proc/meminfo").read().split()[1]) / 1024 / 1024
    swap = re.search(r"SwapTotal:\s+(\d+)", open("/proc/meminfo").read())
    osr = dict(l.split("=", 1) for l in open("/etc/os-release").read().splitlines() if "=" in l)
    rows = [
        ("CPU", f"{cpu.group(1).strip() if cpu else platform.processor()}, {os.cpu_count()} потоків"),
        ("RAM", f"{mem:.1f} ГБ, swap {int(swap.group(1)) / 1024 / 1024:.1f} ГБ" if swap else f"{mem:.1f} ГБ"),
        ("ОС", osr.get("PRETTY_NAME", "?").strip('"')),
        ("ядро", platform.release()),
        ("podman", sh("podman", "--version")),
        ("podman-compose", sh("podman-compose", "--version").splitlines()[-1:][0] if shutil.which("podman-compose") else "немає"),
        ("мережевий стек podman", sh("podman", "info", "--format", "{{.Host.NetworkBackend}} {{.Host.RootlessNetworkCmd}}")),
        ("tailscale", (sh("tailscale", "version").splitlines() or ["?"])[0] if shutil.which("tailscale") else "не встановлено"),
        ("python", platform.python_version()),
    ]
    images = sorted({m for f in glob.glob(os.path.join(ROOT, "deploy/roles/*.yml"))
                     for m in re.findall(r"^\s*image:\s*(\S+)", open(f).read(), re.M)})
    out = [f"## {name}", "", f"Знято {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z}, інвентар `{inv}`.", "",
           "| параметр | значення |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in rows]
    out += ["", "| образ | id | створено |", "|---|---|---|"]
    for img in images:
        info = sh("podman", "image", "inspect", "--format", "{{.Id}} {{.Created}}", img).split()
        out.append(f"| `{img}` | {info[0][:12] if info else 'немає локально'} | {info[1] if len(info) > 1 else ''} |")
    return "\n".join(out)


def ts_ping(host: str) -> str:
    if not shutil.which("tailscale"):
        return f"| {host} | tailscale не встановлено | | | |"
    rtts, via = [], set()
    for _ in range(N):   # -c 1: кожен вимір окремо, інакше tailscale ping зупиняється на першому прямому pong
        line = next((l for l in sh("tailscale", "ping", "-c", "1", "--timeout", "3s", host).splitlines()
                     if l.startswith("pong")), "")
        m = re.search(r"via (\S+(?: \S+)?) in ([\d.]+)ms", line)
        if m:
            via.add("DERP" if m.group(1).startswith("DERP") else "напряму")
            rtts.append(float(m.group(2)))
    if not rtts:
        return f"| {host} | немає відповіді | | | |"
    return (f"| {host} | {statistics.median(rtts):.1f} | {min(rtts):.1f} | {max(rtts):.1f} | "
            f"{', '.join(sorted(via))} ({len(rtts)} з {N}) |")


def tcp_rtt(addr: str) -> str:
    h, _, p = addr.replace("host.containers.internal", "127.0.0.1").rpartition(":")
    rtts = []
    for _ in range(N):
        t = time.perf_counter()
        try:
            socket.create_connection((h, int(p)), timeout=3).close()
            rtts.append((time.perf_counter() - t) * 1000)
        except OSError:
            pass
        time.sleep(0.05)
    return f"{statistics.median(rtts):.2f}" if rtts else "недоступний"


def net_body(name: str, inv: str, dcs: list[dict], others: list[dict]) -> str:
    out = [f"## З {name}", "", f"Знято {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z}, інвентар `{inv}`, "
           f"{N} вимірів.", "", "`tailscale ping` до інших хостів (мс):", "",
           "| до | медіана | мін. | макс. | шлях |", "|---|---|---|---|---|"]
    seen = set()
    for d in others:
        if d["host"] not in seen:
            seen.add(d["host"])
            out.append(ts_ping(d["host"]).replace(f"| {d['host']} |", f"| {d['name']} ({d['host']}) |", 1))
    if not seen:
        out.append("| інших хостів в інвентарі немає | | | | |")
    out += ["", "TCP connect з цього хоста до edge кожного DC (мс, медіана):", "", "| DC | адреса | мс |", "|---|---|---|"]
    for d in dcs:
        if d.get("db", True) is False:
            continue
        a = f"{d['host']}:{d['port_prefix']}8080"
        out.append(f"| {d['name']} | {a} | {tcp_rtt(a)} |")
    return "\n".join(out)


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("env", "net"):
        print(__doc__)
        return 2
    kind, inv = sys.argv[1], sys.argv[2]
    dcs = inventory(inv)
    me, others = mine(dcs)
    name = " ".join(d["name"] for d in me) or socket.gethostname()
    if kind == "env":
        write_block(os.path.join(ROOT, "results/environment.md"), name, "Середовище хостів", env_body(name, inv))
    else:
        write_block(os.path.join(ROOT, "results/network.md"), name, "Мережа між хостами",
                    net_body(name, inv, dcs, others))
    return 0


if __name__ == "__main__":
    sys.exit(main())
