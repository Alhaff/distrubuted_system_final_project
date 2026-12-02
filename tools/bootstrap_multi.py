#!/usr/bin/env python3
"""Старт кількох хостів (S12, make bootstrap-multi). Запускається з будь-якого хоста інвентаря.

    python3 tools/bootstrap_multi.py deploy/inventory.yml [--wait 600]

Порядок (ARCHITECTURE.md 10.3, helper.md "Чекліст"):
  1. БД-ролі: чекає всі вузли PG (coordinator, його standby, primary і standby шардів) і члени rs0
     за адресами з .env (на кількох ноутбуках 100.x). PG: SELECT 1, а не pg_isready (той каже "готово"
     ще під час initdb). Mongo: ping з directConnection.
  2. Citus: citus_set_coordinator_host і citus_add_node кожного primary шарда з адресою, яку бачать
     інші вузли (з .env, не ім'я контейнера). citus_add_node для вже доданого вузла нічого не змінює.
     Якщо схеми або розподілених функцій ще немає (coord-init не дочекався чужих workers), перезапускає
     coord-init, коли coordinator на цьому хості, інакше підказує, де це зробити.
  3. rs0: rs.initiate першим членом MONGO_RS_MEMBERS, якщо ще не ініціалізовано, далі з PRIMARY по одному
     rs.add відсутніх членів і rs.addArb arbiter-а. Чекає, поки всі члени PRIMARY / SECONDARY / ARBITER.
  4. events (Redpanda), edge кожного DC, obs (Prometheus): чекає TCP або HTTP.
Повторний запуск нічого не ламає: кожен крок спершу дивиться, чи вже зроблено.
Адреси host.containers.internal (локальний інвентар) з хоста замінюються на 127.0.0.1, у дані йдуть як є.
Код виходу 1, якщо якийсь крок не встиг за --wait секунд.
"""
import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import psycopg
import pymongo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PG = dict(dbname=os.environ.get("PG_DB", "uz"), user=os.environ.get("PG_USER", "uz"),
          password=os.environ.get("PG_PASSWORD", "uz"), connect_timeout=2)
READY_SQL = """SELECT to_regclass('seat_inventory') IS NOT NULL AND EXISTS (
  SELECT 1 FROM pg_dist_object WHERE objid = to_regprocedure('book_refund(bigint,uuid,timestamptz)')
     AND distribution_argument_index IS NOT NULL)"""
T0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - T0:6.1f} с] {msg}", flush=True)


def local(a: str) -> str:
    return a.replace("host.containers.internal", "127.0.0.1")


def split(a: str) -> tuple[str, int]:
    h, _, p = local(a).rpartition(":")
    return h, int(p)


def load_env(inv: str) -> tuple[dict, list[str]]:
    plan = [sys.executable, os.path.join(ROOT, "deploy/plan.py"), inv]
    subprocess.run(plan, check=True, stdout=subprocess.DEVNULL)
    dcs = subprocess.run(plan + ["--list"], check=True, capture_output=True, text=True).stdout.split()
    env = {}
    with open(os.path.join(ROOT, "deploy/hosts", f"{dcs[0]}.env")) as f:
        for line in f:
            k, sep, v = line.strip().partition("=")
            if sep and not k.startswith("#"):
                env[k] = v
    return env, dcs


def wait(what: str, ok, deadline: float) -> bool:
    while True:
        if ok():
            log(f"{what}: готово")
            return True
        if time.time() > deadline:
            log(f"{what}: ТАЙМАУТ")
            return False
        time.sleep(2)


def pg_ok(a: str) -> bool:
    h, p = split(a)
    try:
        with psycopg.connect(host=h, port=p, **PG) as c:
            c.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False


def mongo(a: str) -> pymongo.MongoClient:
    h, p = split(a)
    return pymongo.MongoClient(h, p, directConnection=True, serverSelectionTimeoutMS=2000)


def mongo_ok(a: str) -> bool:
    try:
        with mongo(a) as c:
            c.admin.command("ping")
        return True
    except pymongo.errors.PyMongoError:
        return False


def tcp_ok(a: str) -> bool:
    try:
        socket.create_connection(split(a), timeout=2).close()
        return True
    except OSError:
        return False


def http_ok(url: str) -> bool:
    try:
        urllib.request.urlopen(url, timeout=3)
        return True
    except urllib.error.HTTPError as e:   # nginx на / віддає 404: процес живий
        return e.code < 500
    except OSError:
        return False


def citus(env: dict, deadline: float) -> bool:
    coord = env["COORD_ADDR"]
    workers = [env[k] for k in sorted(env) if k.startswith("SHARD_") and k.endswith("_PRIMARY_ADDR") and env[k]]
    h, p = split(coord)
    with psycopg.connect(host=h, port=p, autocommit=True, **PG) as c:
        have = {f"{n}:{port}" for n, port in c.execute(
            "SELECT nodename, nodeport FROM pg_dist_node WHERE groupid > 0").fetchall()}
        ch, cp = coord.rsplit(":", 1)
        c.execute("SELECT citus_set_coordinator_host(%s, %s)", (ch, int(cp)))
        for w in workers:
            wh, wp = w.rsplit(":", 1)
            c.execute("SELECT citus_add_node(%s, %s)", (wh, int(wp)))
            log(f"citus_add_node {w}: {'вже був' if w in have else 'додано'}")
        nodes = c.execute("SELECT nodename || ':' || nodeport || ' ' || noderole FROM pg_dist_node "
                          "ORDER BY nodeid").fetchall()
        log("pg_dist_node: " + ", ".join(n for (n,) in nodes))
        if c.execute(READY_SQL).fetchone()[0]:
            log("схема і розподілені функції: є")
            return True
    # coord-init (роль coord) накочує schema.sql і функції; на кількох хостах міг не дочекатись workers
    dc = next((d for d in DCS if subprocess.run(
        ["podman", "container", "exists", f"{d}_coord-init_1"]).returncode == 0
        and pg_coord_here(d, coord)), None)
    if dc is None:
        log("схеми ще немає: на хості coordinator виконай podman start -a <dc>_coord-init_1")
    else:
        log(f"схеми ще немає: podman start -a {dc}_coord-init_1")
        subprocess.run(["podman", "start", "-a", f"{dc}_coord-init_1"], stdout=subprocess.DEVNULL)

    def ready() -> bool:
        try:
            with psycopg.connect(host=h, port=p, **PG) as c:
                return bool(c.execute(READY_SQL).fetchone()[0])
        except psycopg.Error:
            return False
    return wait("схема і розподілені функції", ready, deadline)


def pg_coord_here(dc: str, coord: str) -> bool:
    out = subprocess.run(["podman", "port", f"{dc}_coord_1"], capture_output=True, text=True).stdout
    return out.strip().endswith(":" + coord.rsplit(":", 1)[1])


def rs0(env: dict, deadline: float) -> bool:
    members = [m.strip() for m in env.get("MONGO_RS_MEMBERS", "").split(",") if m.strip()]
    arbiter = env.get("MONGO_ARBITER_ADDR", "").strip()
    with mongo(members[0]) as c:
        try:
            c.admin.command("replSetGetStatus")
            log("rs0 вже ініціалізовано")
        except pymongo.errors.OperationFailure as e:
            if e.code != 94:   # NotYetInitialized
                raise
            c.admin.command("replSetInitiate", {"_id": "rs0", "members": [{"_id": 0, "host": members[0]}]})
            log(f"rs.initiate {members[0]}")
    want = members + ([arbiter] if arbiter else [])
    while time.time() < deadline:
        prim = next((m for m in members if _is_primary(m)), None)
        if prim is None:
            time.sleep(2)
            continue
        with mongo(prim) as c:
            conf = c.admin.command("replSetGetConfig")["config"]
            have = {m["host"] for m in conf["members"]}
            missing = [m for m in members if m not in have]
            add = None
            if missing:
                add = {"host": missing[0]}
            elif arbiter and arbiter not in have:
                c.admin.command({"setDefaultRWConcern": 1, "defaultWriteConcern": {"w": "majority"}})
                add = {"host": arbiter, "arbiterOnly": True}
            if add:   # rs.add за раз приймає одного голосуючого
                add["_id"] = max(m["_id"] for m in conf["members"]) + 1
                conf["members"].append(add)
                conf["version"] += 1
                try:
                    c.admin.command("replSetReconfig", conf)
                    log(f"rs.add {add['host']}{' (arbiter)' if add.get('arbiterOnly') else ''}")
                except pymongo.errors.OperationFailure as e:
                    log(f"reconfig: {e.details.get('errmsg', e)}")   # healthcheck члена міг випередити
                continue
            st = {m["name"]: m["stateStr"] for m in c.admin.command("replSetGetStatus")["members"]}
            if all(st.get(m) in ("PRIMARY", "SECONDARY", "ARBITER") for m in want):
                log("rs0: " + ", ".join(f"{k} {v}" for k, v in st.items()))
                return True
        time.sleep(2)
    log("rs0: ТАЙМАУТ")
    return False


def _is_primary(a: str) -> bool:
    try:
        with mongo(a) as c:
            return bool(c.admin.command("hello").get("isWritablePrimary"))
    except pymongo.errors.PyMongoError:
        return False


def main() -> int:
    global DCS
    ap = argparse.ArgumentParser()
    ap.add_argument("inventory")
    ap.add_argument("--wait", type=float, default=float(os.environ.get("WAIT_S", 600)))
    a = ap.parse_args()
    env, DCS = load_env(a.inventory)
    deadline = time.time() + a.wait
    pg_nodes = [*dict.fromkeys(env[k] for k in sorted(env)
                if (k in ("COORD_ADDR", "COORD_STANDBY_ADDR") or (k.startswith("SHARD_") and k.endswith("_ADDR")))
                and env[k])]
    mongos = [m for m in env.get("MONGO_RS_MEMBERS", "").split(",") if m] + \
        [x for x in [env.get("MONGO_ARBITER_ADDR", "")] if x]
    log(f"інвентар {a.inventory}, DC: {' '.join(DCS)}")

    ok = True
    log("1. БД-ролі")
    for n in pg_nodes:
        ok &= wait(f"PG {n}", lambda n=n: pg_ok(n), deadline)
    for m in mongos:
        ok &= wait(f"Mongo {m}", lambda m=m: mongo_ok(m), deadline)
    if not ok:
        return 1
    log("2. Citus: workers")
    ok &= citus(env, deadline)
    log("3. rs0")
    ok &= rs0(env, deadline)
    log("4. events, edge, obs")
    if env.get("KAFKA_ADDR"):
        ok &= wait(f"Redpanda {env['KAFKA_ADDR']}", lambda: tcp_ok(env["KAFKA_ADDR"]), deadline)
    for dc in DCS:
        e = env.get(f"{dc.upper().replace('-', '_')}_EDGE_ADDR")
        if e and subprocess.run([sys.executable, os.path.join(ROOT, "deploy/plan.py"), a.inventory,
                                 "--role", "edge"], capture_output=True, text=True).stdout.split().count(dc):
            ok &= wait(f"edge {dc} {e}", lambda e=e: http_ok(f"http://{local(e)}/"), deadline)
    obs = subprocess.run([sys.executable, os.path.join(ROOT, "deploy/plan.py"), a.inventory, "--role", "obs"],
                         capture_output=True, text=True).stdout.split()
    for dc in obs:
        pr = env[f"{dc.upper().replace('-', '_')}_PROMETHEUS_ADDR"]
        ok &= wait(f"obs {dc} Prometheus {pr}", lambda pr=pr: http_ok(f"http://{local(pr)}/-/ready"), deadline)
    log("bootstrap-multi: " + ("усе готово" if ok else "є помилки"))
    return 0 if ok else 1


DCS: list[str] = []
if __name__ == "__main__":
    sys.exit(main())
