#!/usr/bin/env python3
"""Генерує deploy/hosts/<dc>.env з інвентаря за схемою портів (contracts/roles.md).

S0: лише .env і список ролей з інвентаря. Автоматична розкладка ролей
(primary/standby, coordinator, голоси Mongo) додається в S7.
S5: REDIS_QUEUE_ADDR (Redis спільної черги: DC queue_dc з інвентаря, інакше перший DC з роллю edge)
і ADMISSION_SECRET (змінна оточення ADMISSION_SECRET, інакше admission_secret з інвентаря, інакше
локальний ключ розробки). На всіх хостах plan.py має отримати той самий секрет.
S6: COORD_ADDR (DC з роллю coord), SHARD_<N>_PRIMARY_ADDR (DC з роллю shard-primary у порядку
інвентаря, N з 1), BOOKING_DB_ADDR (worker свого DC, інакше coordinator, див. booking_db_addr()).

Використання:
    python3 deploy/plan.py deploy/inventory.local.yml          # згенерувати .env усіх DC
    python3 deploy/plan.py deploy/inventory.local.yml --list   # імена DC
    python3 deploy/plan.py deploy/inventory.local.yml --files dc-a  # аргументи -f для podman-compose
"""
import argparse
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
}


def port(prefix: int, suffix: int) -> int:
    p = int(f"{prefix}{suffix:04d}")
    assert 1024 < p < 65536, f"порт {p} поза межами (rootless, < 65536)"
    return p


def env_key(dc_name: str) -> str:
    return dc_name.upper().replace("-", "_")  # dc-a -> DC_A


DEV_SECRET = "uz-local-dev-secret"


def load(path: str) -> tuple[list[dict], dict]:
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
        for r in d.get("roles", []):
            if not (ROLES_DIR / f"{r}.yml").exists():
                sys.exit(f"plan.py: немає role-файлу deploy/roles/{r}.yml для {d['name']}")
        if not d.get("roles"):
            sys.exit(f"plan.py: для {d['name']} не задано roles (автоматична розкладка буде в S7)")
    queue_dc = inv.get("queue_dc") or next((d["name"] for d in dcs if "edge" in d["roles"]), names[0])
    if queue_dc not in names:
        sys.exit(f"plan.py: queue_dc {queue_dc} немає в інвентарі")
    q = next(d for d in dcs if d["name"] == queue_dc)
    shared = {
        "REDIS_QUEUE_ADDR": f"{q['host']}:{port(q['port_prefix'], PORTS['REDIS_PORT'])}",
        "ADMISSION_SECRET": os.environ.get("ADMISSION_SECRET") or inv.get("admission_secret") or DEV_SECRET,
    }
    coords = [d for d in dcs if "coord" in d["roles"]]
    if len(coords) > 1:
        sys.exit("plan.py: роль coord має бути рівно в одному DC")
    if coords:
        c = coords[0]
        shared["COORD_ADDR"] = f"{c['host']}:{port(c['port_prefix'], PORTS['PG_COORD_PORT'])}"
    shards = [d for d in dcs if "shard-primary" in d["roles"]]
    for n, d in enumerate(shards, 1):
        shared[f"SHARD_{n}_PRIMARY_ADDR"] = f"{d['host']}:{port(d['port_prefix'], PORTS['PG_SHARD_PRIMARY_PORT'])}"
    return dcs, shared


def booking_db_addr(dc: dict, shared: dict) -> str:
    """Рішення S6 ("query from any node", STATUS.md): Booking API ходить у worker свого DC.
    Метадані Citus синхронізовані на workers, тож виклик book_hold з worker-а виконується локально,
    якщо шард рейсу на ньому, або делегується одним запитом на worker шарда. Через coordinator
    той самий виклик завжди коштує ще один перехід (і міжрегіональний RTT, якщо coordinator в іншому DC).
    DDL на worker-і заборонене, тому тести накочують функції на COORD_ADDR.
    DC без shard-primary ходить через coordinator."""
    if "shard-primary" in dc["roles"]:
        return f"{dc['host']}:{port(dc['port_prefix'], PORTS['PG_SHARD_PRIMARY_PORT'])}"
    return shared.get("COORD_ADDR", "")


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
    lines += ["", "# Адреси всіх DC (HOST:PORT)", f"DCS={','.join(d['name'] for d in dcs)}"]
    for d in dcs:
        key = env_key(d["name"])
        lines.append(f"{key}_HOST={d['host']}")
        for k, s in PORTS.items():
            lines.append(f"{key}_{k.removesuffix('_PORT')}_ADDR={d['host']}:{port(d['port_prefix'], s)}")
    lines += ["", "# Спільне для всіх DC (S5: черга допуску; S6: Citus)"]
    lines += [f"{k}={v}" for k, v in shared.items()]
    lines += ["", "# Куди ходить Booking API цього DC (S6)", f"BOOKING_DB_ADDR={booking_db_addr(dc, shared)}"]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("inventory")
    ap.add_argument("--list", action="store_true", help="вивести імена DC")
    ap.add_argument("--files", metavar="DC", help="вивести -f аргументи role-файлів для DC")
    a = ap.parse_args()
    dcs, shared = load(a.inventory)

    if a.list:
        print(" ".join(d["name"] for d in dcs))
        return
    if a.files:
        dc = next((d for d in dcs if d["name"] == a.files), None)
        if dc is None:
            sys.exit(f"plan.py: DC {a.files} немає в інвентарі")
        print(" ".join(f"-f deploy/roles/{r}.yml" for r in dc["roles"]))
        return

    HOSTS_DIR.mkdir(exist_ok=True)
    for dc in dcs:
        out = HOSTS_DIR / f"{dc['name']}.env"
        out.write_text(render(dc, dcs, shared))
        print(f"{out.relative_to(ROOT.parent)}: edge :{port(dc['port_prefix'], PORTS['EDGE_PORT'])}, roles {dc['roles']}")


if __name__ == "__main__":
    main()
