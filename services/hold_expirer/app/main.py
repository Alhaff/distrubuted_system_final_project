"""Hold Expirer (ARCHITECTURE.md розділ 4, contracts/roles.md "Hold Expirer").

Раз на HOLD_EXPIRER_INTERVAL_S бере до HOLD_EXPIRER_BATCH ACTIVE holds з
expires_at < $now і для кожного викликає book_release(..., 'EXPIRED', 'EXPIRED',
'RELEASE_EXPIRED', $now) окремою транзакцією. Нового SQL звільнення немає:
book_release блокує рядок hold (FOR UPDATE), тому дві копії Expirer не звільнять
той самий hold двічі, друга отримає ALREADY або NOT_ACTIVE.

Змінні: PG_ADDR, PG_USER/PG_PASSWORD/PG_DB, DC_NAME,
        HOLD_EXPIRER_INTERVAL_S (1), HOLD_EXPIRER_BATCH (500).
HTTP (/metrics, /healthz) на порту контейнера 8000, назовні EXPIRER_PORT.
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import psycopg
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import metrics as m

DC = m.DC
INTERVAL_S = float(os.environ.get("HOLD_EXPIRER_INTERVAL_S", "1"))
BATCH = int(os.environ.get("HOLD_EXPIRER_BATCH", "500"))
log = logging.getLogger("hold_expirer")

SELECT_EXPIRED = """
SELECT trip_id, hold_id FROM holds
 WHERE status = 'ACTIVE' AND expires_at < %s
 ORDER BY expires_at
 LIMIT %s"""
RELEASE = "SELECT result, seats FROM book_release(%s, %s, 'EXPIRED', 'EXPIRED', 'RELEASE_EXPIRED', %s)"


def conninfo() -> str:
    host, _, port = os.environ.get("PG_ADDR", "localhost:15432").partition(":")
    return psycopg.conninfo.make_conninfo(
        host=host, port=port or "5432", user=os.environ.get("PG_USER", "uz"),
        password=os.environ.get("PG_PASSWORD", "uz"), dbname=os.environ.get("PG_DB", "uz"),
        options=f"-c uz.dc={DC}", application_name=f"expirer-{DC}", connect_timeout=3)


def clock() -> datetime:   # $now для SQL
    return datetime.now(timezone.utc)


async def cycle(conn: psycopg.AsyncConnection, now: datetime, batch: int = BATCH) -> dict[str, int]:
    """Один прохід. Повертає {result: кількість holds} і 'seats' = звільнено місць."""
    rows = await (await conn.execute(SELECT_EXPIRED, (now, batch))).fetchall()
    out = {"seats": 0}
    for trip_id, hold_id in rows:
        result, seats = await (await conn.execute(RELEASE, (trip_id, hold_id, now))).fetchone()
        out[result] = out.get(result, 0) + 1
        if result == "RELEASED":
            out["seats"] += len(seats or [])
    return out


async def loop(state: dict) -> None:
    conn = None
    while True:
        t0 = time.perf_counter()
        try:
            if conn is None or conn.closed:
                conn = await psycopg.AsyncConnection.connect(conninfo(), autocommit=True)
            res = await cycle(conn, clock())
            m.cycle_seconds.labels(DC).observe(time.perf_counter() - t0)
            if res["seats"]:
                m.released_seats_total.labels(DC).inc(res["seats"])
            for r, n in res.items():
                if r != "seats":
                    m.holds_total.labels(DC, r.lower()).inc(n)
            state["last_ok"] = time.time()
        except (psycopg.Error, OSError) as e:
            log.warning("cycle failed: %s: %s", type(e).__name__, e)
            m.cycle_errors_total.labels(DC).inc()
            if conn is not None:
                await conn.close()
            conn = None
        await asyncio.sleep(max(0.0, INTERVAL_S - (time.perf_counter() - t0)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.status = {"last_ok": None}
    task = asyncio.create_task(loop(app.state.status))
    yield
    task.cancel()


app = FastAPI(title="UZ Hold Expirer", lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "dc": DC, "last_ok": app.state.status["last_ok"]}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
