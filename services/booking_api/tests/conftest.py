"""Тести Booking API проти Citus (PG_ADDR, за замовчуванням coordinator dc-a localhost:15432).

Перед сесією накочуємо db/booking_functions.sql і db/trip_wagon.sql (CREATE OR REPLACE), щоб тести
бачили актуальні функції без перестворення томів. DDL дозволене лише на coordinator, тому функції
йдуть на COORD_ADDR (за замовчуванням PG_ADDR), а запити застосунку і тестів на PG_ADDR, який може
бути worker-ом ("query from any node").
"""
import os
import pathlib
import random
from datetime import datetime, timezone

import httpx
import psycopg
import pytest

from app import main

ROOT = pathlib.Path(__file__).resolve().parents[3]
SQL_FILES = [ROOT / "db" / "booking_functions.sql", ROOT / "db" / "trip_wagon.sql"]


@pytest.fixture(scope="session", autouse=True)
def functions():
    host, _, port = os.environ.get("COORD_ADDR", os.environ.get("PG_ADDR", "localhost:15432")).rpartition(":")
    with psycopg.connect(main.conninfo(), host=host, port=port, autocommit=True) as conn:
        for f in SQL_FILES:
            conn.execute(f.read_text())


@pytest.fixture
def db():
    with psycopg.connect(main.conninfo(), autocommit=True) as conn:
        yield conn


class Clock:
    def __init__(self):
        self.t = datetime.now(timezone.utc)

    def __call__(self):
        return self.t

    def shift(self, **kw):
        from datetime import timedelta
        self.t += timedelta(**kw)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(main, "clock", c)
    return c


@pytest.fixture
async def client(clock):
    async with main.app.router.lifespan_context(main.app):
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


@pytest.fixture
def trip(db):
    """Окремий рейс на тест: вагон 5, місця 1..36, клас К, 500 грн."""
    trip_id = random.randint(10**12, 10**13)
    db.execute(
        """INSERT INTO seat_inventory (trip_id, wagon_no, seat_no, seat_class, price_uah)
           SELECT %s, 5, s, 'К', 500 FROM generate_series(1, 36) s""", (trip_id,))
    yield trip_id
    for t in ("seat_inventory", "holds", "orders", "payments", "tickets", "outbox"):
        db.execute(f"DELETE FROM {t} WHERE trip_id = %s", (trip_id,))
