"""Hold Expirer проти Citus coordinator (PG_ADDR, за замовчуванням 127.0.0.1:15432).

Holds створюємо через book_hold з $now у 2000 році: cycle з $now = 2000-01-01 00:05
бачить лише їх, а не живі holds інших тестів.
"""
import asyncio
import random
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import main

T0 = datetime(2000, 1, 1, tzinfo=timezone.utc)
LATER = T0 + timedelta(minutes=5)


@pytest.fixture
def db():
    with psycopg.connect(main.conninfo(), autocommit=True) as conn:
        yield conn


@pytest.fixture
def trip(db):
    trip_id = random.randint(10**12, 10**13)
    db.execute("""INSERT INTO seat_inventory (trip_id, wagon_no, seat_no, seat_class, price_uah)
                  SELECT %s, 5, s, 'К', 500 FROM generate_series(1, 36) s""", (trip_id,))
    yield trip_id
    for t in ("tickets", "payments", "orders", "holds", "outbox", "seat_inventory"):
        db.execute(f"DELETE FROM {t} WHERE trip_id = %s", (trip_id,))


def make_holds(db, trip_id: int, n: int, seats_each: int = 2) -> list[uuid.UUID]:
    ids = []
    for i in range(n):
        seats = [i * seats_each + k + 1 for k in range(seats_each)]
        hold_id = uuid.uuid4()
        r = db.execute("SELECT result FROM book_hold(%s, 5::smallint, %s::smallint[], 1, %s, %s, %s, %s, %s)",
                       (trip_id, seats, hold_id, uuid.uuid4(), f"exp-{hold_id}", T0,
                        timedelta(minutes=1))).fetchone()
        assert r[0] == "OK", r
        ids.append(hold_id)
    return ids


async def aconn():
    return await psycopg.AsyncConnection.connect(main.conninfo(), autocommit=True)


async def test_releases_expired(db, trip):
    make_holds(db, trip, 3)
    async with await aconn() as c:
        res = await main.cycle(c, LATER)
    assert res.get("RELEASED") == 3 and res["seats"] == 6
    assert db.execute("SELECT count(*) FROM seat_inventory WHERE trip_id = %s AND status = 'FREE'",
                      (trip,)).fetchone()[0] == 36
    assert db.execute("SELECT array_agg(DISTINCT status::text) FROM holds WHERE trip_id = %s",
                      (trip,)).fetchone()[0] == ["EXPIRED"]
    assert db.execute("SELECT array_agg(DISTINCT status::text) FROM orders WHERE trip_id = %s",
                      (trip,)).fetchone()[0] == ["EXPIRED"]
    assert db.execute("SELECT count(*) FROM outbox WHERE trip_id = %s AND type = 'SeatReleased'",
                      (trip,)).fetchone()[0] == 3


async def test_not_expired_yet(db, trip):
    make_holds(db, trip, 2)
    async with await aconn() as c:
        res = await main.cycle(c, T0 + timedelta(seconds=30))
    assert res == {"seats": 0}


async def test_batch_limit(db, trip):
    make_holds(db, trip, 5)
    async with await aconn() as c:
        assert (await main.cycle(c, LATER, batch=2)).get("RELEASED") == 2
        assert (await main.cycle(c, LATER, batch=10)).get("RELEASED") == 3


async def test_two_copies_release_once(db, trip):
    """Дві копії одночасно бачать ті самі holds; кожен hold звільнено рівно один раз."""
    make_holds(db, trip, 12, seats_each=3)
    c1, c2 = await aconn(), await aconn()
    try:
        r1, r2 = await asyncio.gather(main.cycle(c1, LATER), main.cycle(c2, LATER))
    finally:
        await c1.close(); await c2.close()
    assert r1.get("RELEASED", 0) + r2.get("RELEASED", 0) == 12
    assert r1["seats"] + r2["seats"] == 36
    assert db.execute("SELECT count(*) FROM outbox WHERE trip_id = %s AND type = 'SeatReleased'",
                      (trip,)).fetchone()[0] == 12


async def test_release_returns_already(db, trip):
    """book_release повторно для того самого hold: ALREADY, без нових подій."""
    (hold_id,) = make_holds(db, trip, 1)
    assert db.execute(main.RELEASE, (trip, hold_id, LATER)).fetchone()[0] == "RELEASED"
    assert db.execute(main.RELEASE, (trip, hold_id, LATER)).fetchone()[0] == "ALREADY"
    db.execute("UPDATE holds SET status = 'CANCELLED' WHERE trip_id = %s AND hold_id = %s", (trip, hold_id))
    assert db.execute(main.RELEASE, (trip, hold_id, LATER)).fetchone()[0] == "NOT_ACTIVE"
    assert db.execute("SELECT count(*) FROM outbox WHERE trip_id = %s AND type = 'SeatReleased'",
                      (trip,)).fetchone()[0] == 1
