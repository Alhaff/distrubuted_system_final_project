#!/usr/bin/env python3
"""Розкладка ролей по DC і генерація deploy/hosts/<dc>.env (contracts/roles.md, ARCHITECTURE.md 10.3).

Інвентар: список dcs (name, host, port_prefix, db: true|false, roles: необов'язково).
Без roles ролі розкладаються автоматично (S8) за правилами ARCHITECTURE.md 10.3 / helper.md:
  1. primary шарда і його standby на різних DC (standby навхрест / по колу);
  2. coordinator у DC без primary шардів (при 3+ DC з db), його standby в іншому DC;
  3. MongoDB: непарна кількість голосів на різних DC (2 DC: 2 члени + arbiter на клієнті);
  4. кожен DC з db є точкою входу (edge) і має свій k6 (load);
  5. k6 по можливості не на хості з БД: окремий клієнт (db: false) отримує load.
Події (events), Payment Mock і Hold Expirer (services), спостереження (obs) стоять з coordinator.
S11: роль hostmon (CPU і пам'ять контейнерів) отримує перший DC кожного host; поруч з .env пишуться
targets Prometheus deploy/hosts/prometheus/*.json (file_sd, мітка dc у кожного).
Якщо roles задано хоча б в одному DC, явні списки мають бути в усіх (ручна розкладка); standby шарда
тоді йде за першим primary з іншого DC, який ще не має standby, або за standby_of: <dc>.

Змінні .env (крім портів і адрес усіх DC): REDIS_QUEUE_ADDR, ADMISSION_SECRET (S6), COORD_ADDR,
COORD_STANDBY_ADDR, SHARD_<N>_PRIMARY_ADDR, SHARD_<N>_STANDBY_ADDR, SHARD_STANDBY_UPSTREAM_ADDR (лише DC
з shard-standby: за ким він іде), BOOKING_DB_ADDR (S7: worker свого DC, інакше coordinator),
MONGO_RS_MEMBERS (члени з даними, перший ініціалізує rs0), MONGO_ARBITER_ADDR, KAFKA_ADDR, PAYMENT_ADDR,
EDGE_REDIS_ADDRS (S9: Redis усіх DC з edge, для інвалідації кешу Search API).

Використання:
    python3 deploy/plan.py INV                 # згенерувати .env усіх DC і надрукувати таблицю
    python3 deploy/plan.py INV --table         # лише таблиця "DC: ролі, порти"
    python3 deploy/plan.py INV --check         # перевірити правила (код 1, якщо порушено)
    python3 deploy/plan.py INV --list          # DC, які мають що піднімати (up)
    python3 deploy/plan.py INV --files dc-a    # аргументи -f для podman-compose
    python3 deploy/plan.py INV --role obs      # DC з роллю (S11)
    python3 deploy/plan.py INV --ports dc-a    # VAR=порт усіх ролей DC, що піднімаються (S11)
    python3 deploy/plan.py INV --get COORD_ADDR [--dc dc-a] [--local]   # значення з .env;
                                               # --local: host.containers.internal -> 127.0.0.1
"""
import argparse
import json
import os
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent
ROLES_DIR = ROOT / "roles"
HOSTS_DIR = ROOT / "hosts"

# Змінна .env -> суфікс порту (4 цифри). Порт = <префікс DC><суфікс>.
PORTS = {
    "EDGE_PORT": 8080,
    "ADMISSION_PORT": 8010,
    "SEARCH_PORT": 8020,
    "BOOKING_PORT": 8030,
    "PAYMENT_PORT": 8040,
    "EXPIRER_PORT": 8050,
    "RELAY_PORT": 8060,
    "PROJECTOR_PORT": 8070,
    "ROUTER_PORT": 8090,          # S10: router (trip-aware routing) ролі edge
    "REDIS_PORT": 6379,
    "PG_COORD_PORT": 5432,
    "PG_SHARD_PRIMARY_PORT": 5433,
    "PG_SHARD_STANDBY_PORT": 5434,
    "MONGO_PORT": 7017,
    "MONGO_ARBITER_PORT": 7018,
    "KAFKA_PORT": 9092,
    "KAFKA_ADMIN_PORT": 9644,
    "PROMETHEUS_PORT": 9090,
    "GRAFANA_PORT": 3000,
    "PG_EXPORTER_PORT": 9187,
    "MONGO_EXPORTER_PORT": 9216,
    "CONTAINER_EXPORTER_PORT": 9882,   # S11: prometheus-podman-exporter (роль hostmon, один на хост)
}

# Порти, які роль публікує (для таблиці). Ролі в порядку виводу.
ROLE_PORTS = {
    "edge": ["EDGE_PORT", "ADMISSION_PORT", "SEARCH_PORT", "BOOKING_PORT", "ROUTER_PORT", "REDIS_PORT"],
    "coord": ["PG_COORD_PORT"],
    "coord-standby": ["PG_COORD_PORT"],
    "shard-primary": ["PG_SHARD_PRIMARY_PORT"],
    "shard-standby": ["PG_SHARD_STANDBY_PORT"],
    "mongo": ["MONGO_PORT", "MONGO_EXPORTER_PORT"],
    "mongo-arbiter": ["MONGO_ARBITER_PORT"],
    "events": ["KAFKA_PORT", "KAFKA_ADMIN_PORT", "RELAY_PORT", "PROJECTOR_PORT"],
    "services": ["PAYMENT_PORT", "EXPIRER_PORT"],
    "obs": ["PROMETHEUS_PORT", "GRAFANA_PORT", "PG_EXPORTER_PORT"],
    "hostmon": ["CONTAINER_EXPORTER_PORT"],
    "load": [],
}
RUN_ONLY = {"load"}          # не входить в up: k6 запускається разово (make smoke)
LEGACY: set[str] = set()     # тимчасові ролі поза правилами (edge-stub прибрано в S8)
DEV_SECRET = "uz-local-dev-secret"


def port(prefix: int, suffix: int) -> int:
    p = int(f"{prefix}{suffix:04d}")
    assert 1024 < p < 65536, f"порт {p} поза межами (rootless, < 65536)"
    return p


def env_key(dc_name: str) -> str:
    return dc_name.upper().replace("-", "_")  # dc-a -> DC_A


def addr(dc: dict, var: str) -> str:
    return f"{dc['host']}:{port(dc['port_prefix'], PORTS[var])}"


# ---------- розкладка ----------

def auto_layout(dcs: list[dict]) -> None:
    """Заповнює dc['roles'], dc['shard'] (N primary), dc['standby_of'] (N) за правилами."""
    db = [d for d in dcs if d.get("db", True)]
    clients = [d for d in dcs if not d.get("db", True)]
    if not db:
        sys.exit("plan.py: немає жодного DC з db: true")
    for d in dcs:
        d["roles"] = []
    n = len(db)
    if n == 1:
        workers, coord, coord_sb = db, db[0], None
    elif n == 2:
        workers, coord, coord_sb = db, db[1], db[0]
    else:
        workers, coord, coord_sb = db[:-1], db[-1], db[0]
    for i, w in enumerate(workers, 1):
        w["shard"] = i
    if len(workers) > 1:   # standby шарда i на DC наступного шарда (по колу): навхрест для двох
        for i, w in enumerate(workers):
            workers[(i + 1) % len(workers)]["standby_of"] = w["shard"]
    mongo_n = n if n % 2 else (n - 1 if n > 2 else 2)
    mongo = db[:mongo_n]
    arbiter = clients[0] if (n == 2 and clients) else None
    for d in db:
        r = ["edge"]
        if d is coord:
            r.append("coord")
        if d is coord_sb:
            r.append("coord-standby")
        if "shard" in d:
            r.append("shard-primary")
        if "standby_of" in d:
            r.append("shard-standby")
        if d in mongo:
            r.append("mongo")
        if d is coord:
            r += ["events", "services", "obs"]
        r.append("load")
        d["roles"] = r
    for c in clients:
        c["roles"] = (["mongo-arbiter"] if c is arbiter else []) + ["load"]


def manual_layout(dcs: list[dict]) -> None:
    prim = [d for d in dcs if "shard-primary" in d["roles"]]
    for i, d in enumerate(prim, 1):
        d["shard"] = i
    taken = set()
    for d in dcs:
        if "shard-standby" not in d["roles"]:
            continue
        if d.get("standby_of"):
            t = next((p for p in prim if p["name"] == d["standby_of"]), None)
            if t is None:
                sys.exit(f"plan.py: standby_of {d['standby_of']} у {d['name']} не є shard-primary")
        else:
            t = next((p for p in prim if p is not d and p["shard"] not in taken), None)
            if t is None:
                sys.exit(f"plan.py: shard-standby у {d['name']} немає за ким іти")
        d["standby_of"] = t["shard"]
        taken.add(t["shard"])


def load(path: str) -> tuple[list[dict], dict, bool]:
    inv = yaml.safe_load(pathlib.Path(path).read_text())
    dcs = inv["dcs"]
    names = [d["name"] for d in dcs]
    prefixes = [d["port_prefix"] for d in dcs]
    if len(set(names)) != len(names):
        sys.exit("plan.py: імена DC повторюються")
    if len(set(prefixes)) != len(prefixes):
        sys.exit("plan.py: port_prefix повторюються")
    for d in dcs:
        if d["port_prefix"] not in range(1, 7):
            sys.exit(f"plan.py: port_prefix {d['port_prefix']} для {d['name']} має бути 1..6")
    explicit = [d for d in dcs if d.get("roles")]
    manual = bool(explicit)
    if manual and len(explicit) != len(dcs):
        sys.exit("plan.py: roles задано лише в частині DC; або в усіх, або в жодному (автоматична розкладка)")
    if manual:
        for d in dcs:
            for r in d["roles"]:
                if r not in ROLE_PORTS and r not in LEGACY:
                    sys.exit(f"plan.py: невідома роль {r} у {d['name']}")
        manual_layout(dcs)
    else:
        auto_layout(dcs)
    assign_hostmon(dcs)
    return dcs, shared_env(inv, dcs), manual


def assign_hostmon(dcs: list[dict]) -> None:
    """S11: CPU і пам'ять контейнерів знімає prometheus-podman-exporter, по одному на фізичний хост
    (він бачить усі контейнери користувача). Роль отримує перший DC кожного host, не з інвентаря."""
    seen = set()
    for d in dcs:
        if d["host"] not in seen and "hostmon" not in d["roles"]:
            d["roles"].insert(len(d["roles"]) - ("load" in d["roles"]), "hostmon")
        seen.add(d["host"])


def first(dcs: list[dict], role: str) -> dict | None:
    return next((d for d in dcs if role in d["roles"]), None)


def shared_env(inv: dict, dcs: list[dict]) -> dict:
    names = [d["name"] for d in dcs]
    queue_dc = inv.get("queue_dc") or next((d["name"] for d in dcs if "edge" in d["roles"]), names[0])
    if queue_dc not in names:
        sys.exit(f"plan.py: queue_dc {queue_dc} немає в інвентарі")
    q = next(d for d in dcs if d["name"] == queue_dc)
    env = {
        "REDIS_QUEUE_ADDR": addr(q, "REDIS_PORT"),
        "ADMISSION_SECRET": os.environ.get("ADMISSION_SECRET") or inv.get("admission_secret") or DEV_SECRET,
    }
    if c := first(dcs, "coord"):
        env["COORD_ADDR"] = addr(c, "PG_COORD_PORT")
    if c := first(dcs, "coord-standby"):
        env["COORD_STANDBY_ADDR"] = addr(c, "PG_COORD_PORT")
    for d in sorted((d for d in dcs if "shard" in d), key=lambda d: d["shard"]):
        n = d["shard"]
        env[f"SHARD_{n}_PRIMARY_ADDR"] = addr(d, "PG_SHARD_PRIMARY_PORT")
        sb = next((s for s in dcs if s.get("standby_of") == n), None)
        if sb:
            env[f"SHARD_{n}_STANDBY_ADDR"] = addr(sb, "PG_SHARD_STANDBY_PORT")
    members = [addr(d, "MONGO_PORT") for d in dcs if "mongo" in d["roles"]]
    if members:
        env["MONGO_RS_MEMBERS"] = ",".join(members)
    if a := first(dcs, "mongo-arbiter"):
        env["MONGO_ARBITER_ADDR"] = addr(a, "MONGO_ARBITER_PORT")
    if e := first(dcs, "events"):
        env["KAFKA_ADDR"] = addr(e, "KAFKA_PORT")
    # S9: Redis кожного DC з edge, Projector чистить у них кеш наявності Search API
    edge_redis = [addr(d, "REDIS_PORT") for d in dcs if "edge" in d["roles"]]
    if edge_redis:
        env["EDGE_REDIS_ADDRS"] = ",".join(edge_redis)
    if s := first(dcs, "services"):
        env["PAYMENT_ADDR"] = addr(s, "PAYMENT_PORT")
    # S14a: демо-UI читає Prometheus через /prom/ свого nginx (смужка стану)
    if o := first(dcs, "obs"):
        env["PROMETHEUS_ADDR"] = addr(o, "PROMETHEUS_PORT")
    return env


def booking_db_addr(dc: dict, shared: dict) -> str:
    """Рішення S7 ("query from any node", STATUS.md): Booking API ходить у worker свого DC.
    Метадані Citus синхронізовані на workers, тож виклик book_hold з worker-а виконується локально,
    якщо шард рейсу на ньому, або делегується одним запитом на worker шарда. Через coordinator
    той самий виклик завжди коштує ще один перехід (і міжрегіональний RTT, якщо coordinator в іншому DC).
    DDL на worker-і заборонене, тому тести накочують функції на COORD_ADDR.
    DC без shard-primary ходить через coordinator."""
    if "shard-primary" in dc["roles"]:
        return addr(dc, "PG_SHARD_PRIMARY_PORT")
    return shared.get("COORD_ADDR", "")


def booking_db_fallback(dc: dict, shared: dict) -> str:
    """E7: після failover і rejoin вузол BOOKING_DB_ADDR може стати standby (read-only). Booking API
    з'єднується з першим вузлом списку, що приймає запис (libpq target_session_attrs=read-write):
    BOOKING_DB_ADDR, другий PG-контейнер шарда цього DC, coordinator, standby coordinator."""
    out = []
    if "shard-standby" in dc["roles"]:
        out.append(addr(dc, "PG_SHARD_STANDBY_PORT"))
    out += [shared.get("COORD_ADDR", ""), shared.get("COORD_STANDBY_ADDR", "")]
    first = booking_db_addr(dc, shared)
    return ",".join(a for a in dict.fromkeys(out) if a and a != first)


# ---------- перевірка правил ----------

def check(dcs: list[dict], shared: dict) -> tuple[list[str], list[str]]:
    """Повертає (порушення, попередження)."""
    errs, warns = [], []
    db = [d for d in dcs if d.get("db", True)]
    by_role = lambda r: [d["name"] for d in dcs if r in d["roles"]]
    for d in dcs:
        rs = d["roles"]
        for r in rs:
            if rs.count(r) > 1:
                errs.append(f"{d['name']}: роль {r} двічі (порт {ROLE_PORTS.get(r)} зайнятий двічі)")
        if "coord" in rs and "coord-standby" in rs:
            errs.append(f"{d['name']}: coord і coord-standby в одному DC (правило 1, спільний порт 5432)")
        if "standby_of" in d and d.get("shard") == d["standby_of"]:
            errs.append(f"{d['name']}: primary і standby шарда {d['shard']} в одному DC (правило 1)")
        for r in set(rs) - RUN_ONLY:
            if r not in LEGACY and not (ROLES_DIR / f"{r}.yml").exists():
                warns.append(f"{d['name']}: роль {r} ще без файлу deploy/roles/{r}.yml, у up пропускається")
        if r := set(rs) & LEGACY:
            warns.append(f"{d['name']}: тимчасова роль {', '.join(r)}")
    coords = by_role("coord")
    if len(coords) != 1:
        errs.append(f"coord має бути рівно в одному DC, зараз {coords}")
    shards = sorted({d["shard"] for d in dcs if "shard" in d})
    if not shards:
        errs.append("немає жодного shard-primary")
    for n in shards:
        if f"SHARD_{n}_STANDBY_ADDR" not in shared:
            (errs if len(db) > 1 else warns).append(f"шард {n} без standby (правило 1)")
    if not by_role("coord-standby"):
        (errs if len(db) > 1 else warns).append("coordinator без standby")
    if coords:
        c = next(d for d in dcs if d["name"] == coords[0])
        if "shard-primary" in c["roles"]:
            (errs if len(db) >= 3 else warns).append(
                f"coordinator у {c['name']} разом з primary шарда (правило 2; при < 3 DC з db неминуче)")
    votes = by_role("mongo") + by_role("mongo-arbiter")
    if not by_role("mongo"):
        errs.append("немає жодного члена MongoDB")
    elif len(set(votes)) != len(votes):
        errs.append(f"два голоси Mongo в одному DC: {votes} (правило 3)")
    elif len(votes) % 2 == 0:
        errs.append(f"парна кількість голосів Mongo {len(votes)} {votes} (правило 3): "
                    "потрібен третій пристрій з db: false для arbiter")
    elif len(votes) < 3:
        warns.append(f"Mongo з {len(votes)} голосом: відмова DC зупиняє запис (правило 3)")
    for d in db:
        if "edge" not in d["roles"]:
            errs.append(f"{d['name']}: DC з db без edge (правило 4)")
        if "load" not in d["roles"]:
            warns.append(f"{d['name']}: без load (правило 4)")
    for r in ("events", "services", "obs"):
        if len(by_role(r)) > 1:
            errs.append(f"роль {r} у кількох DC: {by_role(r)}")
        elif not by_role(r):
            warns.append(f"роль {r} не розміщено")
    if not [d for d in dcs if not d.get("db", True)]:
        warns.append("немає клієнта (db: false): k6 на хостах з БД (правило 5)")
    return errs, warns


# ---------- вивід ----------

def up_roles(dc: dict) -> list[str]:
    return [r for r in dc["roles"] if r not in RUN_ONLY and (ROLES_DIR / f"{r}.yml").exists()]


def role_label(dc: dict, r: str) -> str:
    if r == "shard-primary":
        return f"shard-{dc['shard']}-primary"
    if r == "shard-standby":
        return f"shard-{dc['standby_of']}-standby"
    return r


def table(dcs: list[dict]) -> str:
    rows = ["| DC | host | ролі | порти |", "|---|---|---|---|"]
    for d in dcs:
        labels, ports = [], []
        for r in d["roles"]:
            mark = "" if r in RUN_ONLY or r in LEGACY or (ROLES_DIR / f"{r}.yml").exists() else " (немає файлу)"
            labels.append(role_label(d, r) + mark)
            ps = [str(port(d["port_prefix"], PORTS[v])) for v in ROLE_PORTS.get(r, [])]
            if ps:
                ports.append(f"{role_label(d, r)} {'/'.join(ps)}")
        rows.append(f"| {d['name']} | {d['host']} | {', '.join(labels)} | {'; '.join(ports)} |")
    return "\n".join(rows)


def render(dc: dict, dcs: list[dict], shared: dict) -> str:
    lines = [
        "# Згенеровано deploy/plan.py. Не редагувати вручну.",
        f"DC_NAME={dc['name']}",
        f"DC_PREFIX={dc['port_prefix']}",
        f"HOST_ADDR={dc['host']}",
        f"ROLES={','.join(dc['roles'])}",
        "",
        "# Власні опубліковані порти",
    ]
    lines += [f"{k}={port(dc['port_prefix'], s)}" for k, s in PORTS.items()]
    # DCS: лише DC з edge (клієнт db: false сюди не входить: k6 regions.js, admission per-dc, router, UI)
    lines += ["", "# Адреси всіх DC (HOST:PORT)", f"DCS={','.join(d['name'] for d in dcs if 'edge' in d['roles'])}"]
    for d in dcs:
        key = env_key(d["name"])
        lines.append(f"{key}_HOST={d['host']}")
        for k, s in PORTS.items():
            lines.append(f"{key}_{k.removesuffix('_PORT')}_ADDR={d['host']}:{port(d['port_prefix'], s)}")
    lines += ["", "# Спільне для всіх DC (розкладка ролей)"]
    lines += [f"{k}={v}" for k, v in shared.items()]
    lines += ["", "# Цей DC", f"BOOKING_DB_ADDR={booking_db_addr(dc, shared)}",
              f"BOOKING_DB_FALLBACK={booking_db_fallback(dc, shared)}"]
    if "standby_of" in dc:
        lines.append(f"SHARD_STANDBY_UPSTREAM_ADDR={shared[f'SHARD_{dc['standby_of']}_PRIMARY_ADDR']}")
    return "\n".join(lines) + "\n"


# ---------- targets Prometheus (S11) ----------

# Сервіси з /metrics: роль -> [(job, змінна порту)]. search: лише search-api-1 (друга копія без порту).
SERVICE_JOBS = {
    "edge": [("booking", "BOOKING_PORT"), ("admission", "ADMISSION_PORT"), ("search", "SEARCH_PORT"),
             ("router", "ROUTER_PORT")],
    "services": [("payment", "PAYMENT_PORT"), ("expirer", "EXPIRER_PORT")],
    "events": [("relay", "RELAY_PORT"), ("projector", "PROJECTOR_PORT")],
}
PG_ROLES = {"coord": "PG_COORD_PORT", "coord-standby": "PG_COORD_PORT",
            "shard-primary": "PG_SHARD_PRIMARY_PORT", "shard-standby": "PG_SHARD_STANDBY_PORT"}


def prom_targets(dcs: list[dict]) -> dict[str, list[dict]]:
    """file_sd для Prometheus ролі obs: файл -> [{targets, labels}], мітка dc у кожного target.
    postgres.json: адреси самих PG (host:port/db), Prometheus ходить до них через postgres_exporter
    ролі obs (multi-target /probe), тому окремий exporter біля кожного PG не потрібен."""
    out = {k: [] for k in ("services", "postgres", "mongodb", "redpanda", "containers")}
    for d in dcs:
        base = {"dc": d["name"]}
        for r in d["roles"]:
            for job, var in SERVICE_JOBS.get(r, []):
                out["services"].append({"targets": [addr(d, var)], "labels": {**base, "job": job}})
            if r in PG_ROLES:
                out["postgres"].append({"targets": [f"{addr(d, PG_ROLES[r])}/uz"],
                                        "labels": {**base, "pg_role": role_label(d, r)}})
        if "mongo" in d["roles"]:
            out["mongodb"].append({"targets": [addr(d, "MONGO_EXPORTER_PORT")], "labels": base})
        if "events" in d["roles"]:
            out["redpanda"].append({"targets": [addr(d, "KAFKA_ADMIN_PORT")], "labels": base})
        if "hostmon" in d["roles"]:
            out["containers"].append({"targets": [addr(d, "CONTAINER_EXPORTER_PORT")],
                                      "labels": {"host_dc": d["name"]}})
    return out


def env_of(text: str) -> dict:
    return dict(l.split("=", 1) for l in text.splitlines() if l and not l.startswith("#") and "=" in l)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("inventory")
    ap.add_argument("--list", action="store_true", help="DC, які мають ролі для up")
    ap.add_argument("--files", metavar="DC", help="-f аргументи role-файлів для DC")
    ap.add_argument("--table", action="store_true", help="таблиця DC: ролі, порти")
    ap.add_argument("--check", action="store_true", help="перевірити правила розкладки")
    ap.add_argument("--get", metavar="VAR", help="значення змінної з .env DC")
    ap.add_argument("--dc", help="DC для --get (за замовчуванням перший)")
    ap.add_argument("--local", action="store_true", help="--get: host.containers.internal -> 127.0.0.1")
    ap.add_argument("--role", metavar="ROLE", help="DC, у яких є роль (S11: obs для Grafana)")
    ap.add_argument("--ports", metavar="DC", help="порти, які публікують ролі DC (S11: check_host.sh)")
    a = ap.parse_args()
    dcs, shared, manual = load(a.inventory)
    by_name = {d["name"]: d for d in dcs}

    if a.list:
        print(" ".join(d["name"] for d in dcs if up_roles(d)))
        return
    if a.files:
        dc = by_name.get(a.files) or sys.exit(f"plan.py: DC {a.files} немає в інвентарі")
        for r in set(dc["roles"]) - RUN_ONLY - set(up_roles(dc)):
            print(f"plan.py: {a.files}: немає deploy/roles/{r}.yml, роль пропущено", file=sys.stderr)
        print(" ".join(f"-f deploy/roles/{r}.yml" for r in up_roles(dc)))
        return
    if a.get:
        dc = by_name.get(a.dc or dcs[0]["name"]) or sys.exit(f"plan.py: DC {a.dc} немає в інвентарі")
        v = env_of(render(dc, dcs, shared)).get(a.get)
        if v is None:
            sys.exit(f"plan.py: змінної {a.get} немає в .env {dc['name']}")
        print(v.replace("host.containers.internal", "127.0.0.1") if a.local else v)
        return
    if a.role:
        print(" ".join(d["name"] for d in dcs if a.role in d["roles"]))
        return
    if a.ports:
        dc = by_name.get(a.ports) or sys.exit(f"plan.py: DC {a.ports} немає в інвентарі")
        print(" ".join(f"{v}={port(dc['port_prefix'], PORTS[v])}" for r in up_roles(dc)
                       for v in ROLE_PORTS.get(r, [])))
        return
    if a.table:
        print(table(dcs))
        return
    errs, warns = check(dcs, shared)
    if a.check:
        print(f"розкладка: {'ручна (roles в інвентарі)' if manual else 'автоматична'}, DC: {len(dcs)}")
        print(table(dcs))
        for w in warns:
            print(f"попередження: {w}")
        for e in errs:
            print(f"ПОРУШЕННЯ: {e}")
        print("правила виконано" if not errs else f"порушень: {len(errs)}")
        sys.exit(1 if errs else 0)
    for e in errs:
        print(f"plan.py: ПОРУШЕННЯ: {e}", file=sys.stderr)

    HOSTS_DIR.mkdir(exist_ok=True)
    for dc in dcs:
        out = HOSTS_DIR / f"{dc['name']}.env"
        out.write_text(render(dc, dcs, shared))
        print(f"{out.relative_to(ROOT.parent)}: {', '.join(role_label(dc, r) for r in dc['roles'])}")
    sd = HOSTS_DIR / "prometheus"
    sd.mkdir(exist_ok=True)
    for name, groups in prom_targets(dcs).items():
        (sd / f"{name}.json").write_text(json.dumps(groups, indent=1) + "\n")
    print(f"{sd.relative_to(ROOT.parent)}/*.json: targets Prometheus (file_sd)")


if __name__ == "__main__":
    main()
