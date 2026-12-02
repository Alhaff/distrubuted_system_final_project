"""Інвентар місць для hold (S9, E3): інтерфейс InventoryRepository і дві реалізації.

INVENTORY_BACKEND=pg (за замовчуванням): book_hold / book_hold_tw у Citus (INVENTORY_KEY), один round trip,
  повний шлях (holds, orders, outbox).
INVENTORY_BACKEND=mongo: колекція wagon_inventory (contracts/mongo.md), один findOneAndUpdate з умовою на всі
  обрані місця і writeConcern majority. Лише hold для порівняння E3: holds, orders і outbox не пишуться,
  тож оплата, скасування і стан замовлення для такого hold дають 404, подій для проєкції немає.
  Ідемпотентність без окремої колекції: hold_id = uuid5(trip_id:Idempotency-Key), повтор знаходить свої місця
  за hold_id. Відмінності від PG: той самий ключ від іншого user_id з тими самими місцями дає REPLAY (PG: 422),
  повтор ключа на іншому вагоні не розпізнається (інший документ).
"""
import asyncio
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

import psycopg

NS = uuid.UUID("6b1d6a40-55a0-4d1b-9a3c-0f3c2d6e8a11")   # простір імен uuid5 Mongo-hold


@dataclass(frozen=True)
class HoldArgs:
    trip_id: int
    wagon_no: int
    seats: list[int]
    user_id: int
    key: str               # Idempotency-Key
    now: datetime          # $now застосунку
    ttl: timedelta


@dataclass
class HoldResult:
    result: str                          # OK | REPLAY | SEAT_TAKEN | KEY_REUSED
    seats: list[int] = field(default_factory=list)   # місця hold або, для SEAT_TAKEN, недоступні
    hold_id: uuid.UUID | None = None
    order_id: uuid.UUID | None = None
    expires_at: datetime | None = None
    amount_uah: Decimal = Decimal(0)


class InventoryRepository(Protocol):
    name: str

    async def hold(self, a: HoldArgs) -> HoldResult: ...

    async def close(self) -> None: ...


# --------------------------------------------------------------------- PostgreSQL / Citus
HOLD_SQL = {
    "trip_id": "SELECT * FROM book_hold(%s, %s::smallint, %s::smallint[], %s, %s, %s, %s, %s, %s)",
    "trip_wagon": "SELECT * FROM book_hold_tw(%s, %s, %s::smallint, %s::smallint[], %s, %s, %s, %s, %s, %s)",
}
HOLD_OWNER_SQL = {
    "trip_id": "SELECT wagon_no, user_id FROM holds WHERE trip_id = %s AND hold_id = %s",
    "trip_wagon": "SELECT wagon_no, user_id FROM holds_tw WHERE trip_wagon = %s AND hold_id = %s",
}


def trip_wagon(trip_id: int, wagon_no: int) -> int:
    return trip_id * 32 + wagon_no


class PgInventory:
    """book_hold (INVENTORY_KEY=trip_id) або book_hold_tw (trip_wagon, E4) через пул Booking API."""

    name = "pg"

    def __init__(self, pool, key: str = "trip_id"):
        if key not in HOLD_SQL:
            raise ValueError(f"INVENTORY_KEY={key}: очікується trip_id або trip_wagon")
        self.pool, self.key = pool, key

    async def hold(self, a: HoldArgs) -> HoldResult:
        shard_key = trip_wagon(a.trip_id, a.wagon_no) if self.key == "trip_wagon" else a.trip_id
        args = (a.trip_id, a.wagon_no, a.seats, a.user_id, uuid.uuid4(), uuid.uuid4(), a.key, a.now, a.ttl)
        if self.key == "trip_wagon":
            args = (shard_key,) + args
        row = None
        for attempt in range(3):
            try:
                async with self.pool.connection() as conn:
                    row = await (await conn.execute(HOLD_SQL[self.key], args)).fetchone()
                break
            except (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure):
                if attempt == 2:
                    raise
                await asyncio.sleep(0.01 * (attempt + 1))
        res = HoldResult(row["result"], list(row["seats"] or []), row["hold_id"], row["order_id"],
                         row["expires_at"], row["amount_uah"] or Decimal(0))
        if res.result == "REPLAY":
            async with self.pool.connection() as conn:
                h = await (await conn.execute(HOLD_OWNER_SQL[self.key], (shard_key, row["hold_id"]))).fetchone()
            if (h["wagon_no"], h["user_id"], sorted(res.seats)) != (a.wagon_no, a.user_id, sorted(a.seats)):
                res.result = "KEY_REUSED"
        return res

    async def close(self) -> None:   # пул належить застосунку
        return None


# --------------------------------------------------------------------- MongoDB (E3)
def mongo_uri() -> str:
    members = os.environ.get("MONGO_RS_MEMBERS", "127.0.0.1:17017")
    topo = "directConnection=true" if os.environ.get("MONGO_DIRECT", "0") == "1" else "replicaSet=rs0"
    return f"mongodb://{members}/?{topo}"


class MongoInventory:
    """wagon_inventory: один документ на вагон, hold = один findOneAndUpdate, w: majority."""

    name = "mongo"

    def __init__(self, uri: str | None = None, db: str | None = None):
        from pymongo import AsyncMongoClient, WriteConcern
        self.client = AsyncMongoClient(uri or mongo_uri(), tz_aware=True, serverSelectionTimeoutMS=3000)
        d = self.client.get_database(db or os.environ.get("MONGO_DB", "uz"),
                                     write_concern=WriteConcern("majority", wtimeout=5000))
        self.coll, self.trips = d.wagon_inventory, d.trips
        self.prices: dict[tuple[int, int], Decimal | None] = {}

    async def price(self, trip_id: int, wagon_no: int) -> Decimal | None:
        """Ціна місця з каталогу trips (статичний, пише лише seed), кеш у пам'яті процесу."""
        k = (trip_id, wagon_no)
        if k not in self.prices:
            t = await self.trips.find_one({"_id": trip_id}, {"wagons": {"$elemMatch": {"no": wagon_no}}})
            w = (t or {}).get("wagons") or [{}]
            self.prices[k] = Decimal(str(w[0]["price_uah"])) if "price_uah" in w[0] else None
        return self.prices[k]

    async def hold(self, a: HoldArgs) -> HoldResult:
        from pymongo import ReturnDocument
        hold_id = uuid.uuid5(NS, f"{a.trip_id}:{a.key}")
        order_id = uuid.uuid5(NS, f"order:{hold_id}")
        until = a.now + a.ttl
        seats = sorted(a.seats)
        price = await self.price(a.trip_id, a.wagon_no)
        if price is None:                  # немає такого рейсу або вагона в каталозі
            return HoldResult("SEAT_TAKEN", seats)
        doc_id = f"{a.trip_id}:{a.wagon_no}"
        busy = {"no": {"$in": seats},
                "$or": [{"status": "SOLD"}, {"status": "HELD", "hold_until": {"$gte": a.now}}]}
        doc = await self.coll.find_one_and_update(
            # seats.hold_id: ключ уже використано (повтор або інші місця), розбираємось нижче
            {"_id": doc_id, "seats.no": {"$all": seats}, "seats.hold_id": {"$ne": str(hold_id)},
             "seats": {"$not": {"$elemMatch": busy}}},
            {"$set": {"seats.$[s].status": "HELD", "seats.$[s].hold_id": str(hold_id),
                      "seats.$[s].hold_until": until},
             "$inc": {"version": 1}},
            array_filters=[{"s.no": {"$in": seats}}], projection={"_id": 1},
            return_document=ReturnDocument.AFTER)
        if doc is not None:
            return HoldResult("OK", seats, hold_id, order_id, until, price * len(seats))

        # не вийшло: повтор того самого ключа, ключ з іншими місцями чи місця зайняті
        cur = await self.coll.find_one({"_id": doc_id}, {"seats": 1})
        by_no = {s["no"]: s for s in (cur or {}).get("seats", [])}
        mine = sorted(n for n, s in by_no.items() if s.get("hold_id") == str(hold_id))
        if mine == seats:
            return HoldResult("REPLAY", seats, hold_id, order_id, by_no[seats[0]]["hold_until"],
                              price * len(seats))
        if mine:
            return HoldResult("KEY_REUSED", mine)
        taken = [n for n in seats if n not in by_no or by_no[n]["status"] == "SOLD"
                 or (by_no[n]["status"] == "HELD" and by_no[n]["hold_until"] >= a.now)]
        return HoldResult("SEAT_TAKEN", taken or seats)

    async def close(self) -> None:
        await self.client.close()


def make_inventory(backend: str, pool, key: str) -> InventoryRepository:
    if backend == "pg":
        return PgInventory(pool, key)
    if backend == "mongo":
        return MongoInventory()
    raise ValueError(f"INVENTORY_BACKEND={backend}: очікується pg або mongo")
