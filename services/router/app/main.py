"""Router: trip-aware routing для nginx ролі edge (S10, ARCHITECTURE.md 6.4 і 10.4).

Раз на ROUTER_INTERVAL_S (5 с) одним запитом до метаданих Citus будує таблицю "рейс, вузол, DC":

    WITH s AS MATERIALIZED (SELECT t, get_shard_id_for_distribution_column('seat_inventory', t) FROM unnest(trips) t)
    SELECT t, nodename, nodeport FROM s JOIN pg_dist_placement USING (shardid) JOIN pg_dist_node (primary) USING (groupid)

Чому get_shard_id_for_distribution_column, а не діапазони hash з pg_dist_shard: nginx не вміє рахувати
hashint8 Citus, тож йому однаково потрібна явна таблиця trip_id -> DC; а щоб заповнити її з діапазонів,
router мав би повторити hash-функцію PostgreSQL у Python. Функцію Citus викликаємо на 3 000 рейсів
одним запитом (близько 10 мс на coordinator), і вона завжди збігається з тим, як Citus реально
розкладає рядки. Список рейсів (DISTINCT trip_id із seat_inventory, близько 0.2 с) оновлюється рідше,
раз на ROUTER_TRIPS_REFRESH_S (60 с): нові рейси рідкість, а вузол шарда міняється при failover.

DC вузла знаходимо за HOST:порт: будь-яка змінна DC_<X>_*_ADDR з .env (plan.py) дає адресу -> DC.
Вузол, якого немає в .env, у таблицю не потрапляє (рейс лишається на локальному Booking API).

Результат у ROUTES_DIR (спільний том з nginx):
  trips.map       рядки "129 dc-b;" (включається в map $trip_id $trip_dc у nginx.conf.template)
  upstreams.conf  upstream edge_<dc> на EDGE_ADDR кожного іншого DC
Файл переписується (tmp + rename) лише при зміні вмісту; nginx -s reload робить watcher у контейнері
nginx (infra/nginx/routes-watch.sh), коли змінюється контрольна сума файлів.

Метадані читаємо з COORD_ADDR, якщо він недоступний, з BOOKING_DB_ADDR (worker свого DC: з Citus 11
метадані синхронізуються на workers). Помилка циклу лишає попередню таблицю.

Змінні: DC_NAME, DCS, COORD_ADDR, BOOKING_DB_ADDR, DC_<X>_*_ADDR (env_file .env DC), PG_USER/PG_PASSWORD/PG_DB,
        ROUTER_INTERVAL_S (5), ROUTER_TRIPS_REFRESH_S (60), ROUTES_DIR (/routes).
HTTP: /healthz, /metrics, /routes (JSON: trip_id -> dc, для k6 regions.js) на порту 8000, назовні ROUTER_PORT.
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import metrics as m

DC = m.DC
INTERVAL_S = float(os.environ.get("ROUTER_INTERVAL_S", "5"))
TRIPS_REFRESH_S = float(os.environ.get("ROUTER_TRIPS_REFRESH_S", "60"))
ROUTES_DIR = Path(os.environ.get("ROUTES_DIR", "/routes"))
log = logging.getLogger("router")

SELECT_TRIPS = "SELECT DISTINCT trip_id FROM seat_inventory ORDER BY 1"
# MATERIALIZED: інакше планувальник кличе get_shard_id на кожну пару (рейс, placement), 1.8 с замість 10 мс
SELECT_ROUTES = """
WITH s AS MATERIALIZED (
    SELECT t.trip_id, get_shard_id_for_distribution_column('seat_inventory', t.trip_id) AS shardid
      FROM unnest(%s::bigint[]) AS t(trip_id))
SELECT s.trip_id, n.nodename, n.nodeport
  FROM s
  JOIN pg_dist_placement p USING (shardid)
  JOIN pg_dist_node n ON n.groupid = p.groupid AND n.noderole = 'primary' AND n.isactive"""


def env_key(dc: str) -> str:
    return dc.upper().replace("-", "_")


def dcs(env=os.environ) -> list[str]:
    return [d for d in env.get("DCS", DC).split(",") if d]


def addr_index(env=os.environ) -> dict[str, str]:
    """HOST:порт -> DC з усіх DC_<X>_*_ADDR (адреси .env від plan.py)."""
    out = {}
    for dc in dcs(env):
        prefix = env_key(dc) + "_"
        for k, v in env.items():
            if k.startswith(prefix) and k.endswith("_ADDR") and v:
                out[v] = dc
    return out


def edge_addrs(env=os.environ) -> dict[str, str]:
    return {dc: env[f"{env_key(dc)}_EDGE_ADDR"] for dc in dcs(env) if env.get(f"{env_key(dc)}_EDGE_ADDR")}


def build_table(rows, index: dict[str, str]) -> tuple[dict[int, str], set[str]]:
    """rows (trip_id, nodename, nodeport) -> ({trip_id: dc}, невідомі вузли)."""
    table, unknown = {}, set()
    for trip_id, host, port in rows:
        a = f"{host}:{port}"
        dc = index.get(a)
        if dc is None:
            unknown.add(a)
        else:
            table[int(trip_id)] = dc
    return table, unknown


def render_map(table: dict[int, str]) -> str:
    head = "# Згенеровано services/router: trip_id -> DC primary шарда. Не редагувати.\n"
    return head + "".join(f"{t} {d};\n" for t, d in sorted(table.items()))


def render_upstreams(edges: dict[str, str], own: str = DC) -> str:
    out = ["# Згенеровано services/router: edge інших DC (EDGE_ADDR з .env). Не редагувати.\n"]
    for dc, a in sorted(edges.items()):
        if dc != own:
            out.append(f"upstream edge_{dc} {{\n    server {a} max_fails=0;\n    keepalive 32;\n}}\n")
    return "".join(out)


def write_if_changed(path: Path, text: str) -> bool:
    try:
        if path.read_text() == text:
            return False
    except FileNotFoundError:
        pass
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)   # атомарно: nginx не побачить половину файлу
    return True


def conninfo(addr: str) -> str:
    host, _, port = addr.partition(":")
    return psycopg.conninfo.make_conninfo(
        host=host, port=port or "5432", user=os.environ.get("PG_USER", "uz"),
        password=os.environ.get("PG_PASSWORD", "uz"), dbname=os.environ.get("PG_DB", "uz"),
        application_name=f"router-{DC}", connect_timeout=3,
        # E7: без тайм-ауту запит через coordinator висів на з'єднанні з primary за розділом мережі,
        # і таблиця маршрутів не оновлювалась до кінця розділу. Тайм-аут рве запит, loop перепідключається.
        options=f"-c statement_timeout={int(float(os.environ.get('ROUTER_STATEMENT_TIMEOUT_S', '3')) * 1000)}")


def candidates() -> list[str]:
    out = []
    for k in ("COORD_ADDR", "BOOKING_DB_ADDR"):
        a = os.environ.get(k)
        if a and a not in out:
            out.append(a)
    return out


class Router:
    def __init__(self):
        self.index = addr_index()
        self.edges = edge_addrs()
        self.trips: list[int] = []
        self.trips_at = 0.0
        self.table: dict[int, str] = {}
        self.conn: psycopg.AsyncConnection | None = None
        self.source = None
        self.last_ok = None
        self.last_change = None

    async def connect(self) -> psycopg.AsyncConnection:
        if self.conn is not None and not self.conn.closed:
            return self.conn
        err = None
        for a in candidates():
            try:
                self.conn = await psycopg.AsyncConnection.connect(conninfo(a), autocommit=True)
                self.source = a
                return self.conn
            except psycopg.OperationalError as e:
                err = e
        raise err or psycopg.OperationalError("немає COORD_ADDR / BOOKING_DB_ADDR")

    async def refresh(self) -> bool:
        """Один цикл. True, якщо файли для nginx змінились."""
        conn = await self.connect()
        if not self.trips or time.monotonic() - self.trips_at > TRIPS_REFRESH_S:
            self.trips = [r[0] for r in await (await conn.execute(SELECT_TRIPS)).fetchall()]
            self.trips_at = time.monotonic()
        rows = await (await conn.execute(SELECT_ROUTES, (self.trips,))).fetchall()
        table, unknown = build_table(rows, self.index)
        for a in unknown:
            log.warning("вузол %s не знайдено серед DC_*_ADDR, його рейси на локальний Booking API", a)
        m.unknown_nodes.labels(DC).set(len(unknown))
        ROUTES_DIR.mkdir(parents=True, exist_ok=True)
        changed = write_if_changed(ROUTES_DIR / "upstreams.conf", render_upstreams(self.edges))
        changed = write_if_changed(ROUTES_DIR / "trips.map", render_map(table)) or changed
        if changed:
            moved = sum(1 for t, d in table.items() if self.table.get(t) != d)
            log.warning("таблиця маршрутів змінилась: %d рейсів, змінено %d", len(table), moved)
            m.map_changes_total.labels(DC).inc()
            self.last_change = time.time()
            m.last_change.labels(DC).set(self.last_change)
        self.table = table
        counts: dict[str, int] = {d: 0 for d in dcs()}
        for d in table.values():
            counts[d] = counts.get(d, 0) + 1
        for d, n in counts.items():
            m.trips.labels(DC, d).set(n)
        self.last_ok = time.time()
        return changed

    async def loop(self) -> None:
        while True:
            t0 = time.perf_counter()
            try:
                await self.refresh()
                m.refresh_total.labels(DC, "ok").inc()
            except (psycopg.Error, OSError) as e:
                log.warning("refresh failed (%s): %s: %s", self.source, type(e).__name__, e)
                m.refresh_total.labels(DC, "error").inc()
                if self.conn is not None:
                    await self.conn.close()
                self.conn = None
            m.refresh_seconds.labels(DC).observe(time.perf_counter() - t0)
            await asyncio.sleep(max(0.0, INTERVAL_S - (time.perf_counter() - t0)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.router = Router()
    task = asyncio.create_task(app.state.router.loop())
    yield
    task.cancel()


app = FastAPI(title="UZ Router", lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    r = app.state.router
    return {"status": "ok", "dc": DC, "source": r.source, "trips": len(r.table),
            "last_ok": r.last_ok, "last_change": r.last_change}


@app.get("/routes")
async def routes():
    r = app.state.router
    return {"dc": DC, "last_ok": r.last_ok, "last_change": r.last_change,
            "routes": {str(t): d for t, d in sorted(r.table.items())}}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
