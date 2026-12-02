"""InventoryRepository (S9, E3): однакові тести hold для INVENTORY_BACKEND=pg і mongo через HTTP і напряму.

pg: рейс з conftest (seat_inventory, вагон 5, місця 1..36, 500 грн).
mongo: той самий trip_id у базі uz_test: trips (ціна вагона 5) і wagon_inventory "<trip>:5" (36 місць FREE).
Mongo з хоста: MONGO_RS_MEMBERS = PRIMARY з directConnection (make test-booking).
"""
import asyncio
import os
import uuid
from datetime import timedelta

import httpx
import pytest
from pymongo import MongoClient

from app import main
from app.inventory import HoldArgs

MONGO = os.environ.get("MONGO_RS_MEMBERS", "127.0.0.1:17017")


@pytest.fixture
def mdb():
    c = MongoClient(f"mongodb://{MONGO}/?directConnection=true", tz_aware=True)
    yield c["uz_test"]
    c.close()


@pytest.fixture(params=["pg", "mongo"])
async def inv(request, monkeypatch, trip, clock, mdb):
    backend = request.param
    monkeypatch.setenv("INVENTORY_BACKEND", backend)
    monkeypatch.setenv("MONGO_DB", "uz_test")
    monkeypatch.setenv("MONGO_RS_MEMBERS", MONGO)
    monkeypatch.setenv("MONGO_DIRECT", "1")
    if backend == "mongo":
        mdb.trips.insert_one({"_id": trip, "wagons": [{"no": 5, "type": "К", "layout_id": "kupe_36",
                                                        "price_uah": 500}]})
        mdb.wagon_inventory.insert_one({
            "_id": f"{trip}:5", "trip_id": trip, "wagon_no": 5, "type": "К", "version": 0,
            "seats": [{"no": n, "status": "FREE", "hold_id": None, "hold_until": None} for n in range(1, 37)]})
    async with main.app.router.lifespan_context(main.app):
        assert main.app.state.inventory.name == backend
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c, backend, trip
    if backend == "mongo":
        mdb.trips.delete_one({"_id": trip})
        mdb.wagon_inventory.delete_one({"_id": f"{trip}:5"})


def held(backend, db, mdb, trip):
    """Номери місць вагона 5 у стані HELD (будь-який hold)."""
    if backend == "pg":
        return sorted(r[0] for r in db.execute(
            "SELECT seat_no FROM seat_inventory WHERE trip_id = %s AND wagon_no = 5 AND status = 'HELD'",
            (trip,)))
    return sorted(s["no"] for s in mdb.wagon_inventory.find_one({"_id": f"{trip}:5"})["seats"]
                  if s["status"] == "HELD")


async def hold(c, trip, seats, user=1, key=None):
    return await c.post(f"/api/booking/trips/{trip}/holds",
                        json={"trip_id": trip, "wagon_no": 5, "seats": seats, "user_id": user},
                        headers={"Idempotency-Key": key or str(uuid.uuid4())})


async def test_hold_ok_and_taken(inv, db, mdb):
    c, backend, trip = inv
    r = await hold(c, trip, [15, 14])
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["seats"] == [14, 15] and j["amount_kop"] == 100000 and j["replayed"] is False
    r2 = await hold(c, trip, [13, 14], user=2)
    assert r2.status_code == 409 and r2.json()["unavailable_seats"] == [14]
    assert held(backend, db, mdb, trip) == [14, 15]           # усе або нічого: 13 вільне


async def test_replay_and_key_reuse(inv):
    c, _, trip = inv
    key = str(uuid.uuid4())
    r1 = await hold(c, trip, [3, 4], key=key)
    r2 = await hold(c, trip, [3, 4], key=key)
    assert (r1.status_code, r2.status_code) == (201, 200)
    assert r2.json()["replayed"] is True and r2.json()["hold_id"] == r1.json()["hold_id"]
    assert r2.json()["expires_at_ms"] == r1.json()["expires_at_ms"]
    r3 = await hold(c, trip, [5], key=key)
    assert r3.status_code == 422 and r3.json()["code"] == "IDEMPOTENCY_KEY_REUSED"


async def test_parallel_one_wins(inv, db, mdb):
    c, backend, trip = inv
    rs = await asyncio.gather(*(hold(c, trip, [7, 8], user=i) for i in range(10)))
    assert sorted(r.status_code for r in rs) == [201] + [409] * 9
    assert held(backend, db, mdb, trip) == [7, 8]


async def test_overlapping_parallel_no_double(inv, db, mdb):
    c, backend, trip = inv
    sets = [[1, 2], [2, 3], [3, 4], [4, 5], [1, 5]] * 4
    rs = await asyncio.gather(*(hold(c, trip, s, user=i) for i, s in enumerate(sets)))
    won = [s for r in rs if r.status_code == 201 for s in r.json()["seats"]]
    assert len(won) == len(set(won)) and held(backend, db, mdb, trip) == sorted(won)


async def test_expired_hold_taken_over(inv, clock, db, mdb):
    c, backend, trip = inv
    assert (await hold(c, trip, [20])).status_code == 201
    clock.shift(seconds=main.HOLD_TTL.total_seconds() + 1)
    r = await hold(c, trip, [20, 21], user=2)
    assert r.status_code == 201, r.text
    assert held(backend, db, mdb, trip) == [20, 21]


async def test_unknown_seat(inv):
    c, _, trip = inv
    r = await hold(c, trip, [40])
    assert r.status_code == 409


async def test_repository_direct(inv, clock):
    """Інтерфейс без HTTP: однаковий HoldResult з обох реалізацій."""
    _, backend, trip = inv
    repo = main.app.state.inventory
    a = HoldArgs(trip, 5, [30, 31], 1, "k-" + uuid.uuid4().hex, clock(), timedelta(minutes=10))
    r = await repo.hold(a)
    assert r.result == "OK" and r.seats == [30, 31] and int(r.amount_uah) == 1000
    assert r.expires_at.timestamp() == pytest.approx((clock() + timedelta(minutes=10)).timestamp(), abs=0.01)
    assert (await repo.hold(a)).result == "REPLAY"
    b = HoldArgs(trip, 5, [31, 32], 2, "k-" + uuid.uuid4().hex, clock(), timedelta(minutes=10))
    r2 = await repo.hold(b)
    assert r2.result == "SEAT_TAKEN" and r2.seats == [31]
