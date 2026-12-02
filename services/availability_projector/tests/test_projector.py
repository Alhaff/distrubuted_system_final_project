"""Availability Projector: apply_batch проти Mongo (база uz_test, MONGO_RS_MEMBERS з directConnection)."""
import json
import os
import random
from datetime import datetime, timezone

import pytest
from pymongo import MongoClient
from pymongo.write_concern import WriteConcern

from app import main
from common import booking_pb2 as pb


@pytest.fixture
def coll():
    c = MongoClient(f"mongodb://{os.environ.get('MONGO_RS_MEMBERS', '127.0.0.1:17017')}/?directConnection=true",
                    tz_aware=True)
    yield c.get_database("uz_test", write_concern=WriteConcern("majority")).availability
    c.close()


@pytest.fixture
def trip(coll):
    t = random.randint(10**12, 10**13)
    coll.insert_one({"_id": t, "by_class": {"К": 36, "П": 54}, "by_wagon": {"5": 36, "7": 54},
                     "seats": {}, "updated_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                     "recent_event_ids": []})
    yield t
    coll.delete_one({"_id": t})


def ev(trip, eid, typ, seats, wagon=5, cls="К", ms=1_800_000_000_000):
    return {"event_id": eid, "type": typ, "trip_id": trip, "wagon_no": wagon, "seats": seats,
            "seat_class": cls, "hold_id": "h", "reason": "RELEASE_REASON_UNSPECIFIED",
            "occurred_at_ms": ms, "dc": "dc-a"}


def test_held_sold_released(coll, trip):
    r = main.apply_batch(coll, [ev(trip, 1, "SEAT_HELD", [14, 15]), ev(trip, 2, "SEAT_SOLD", [14, 15]),
                                ev(trip, 3, "SEAT_HELD", [1]), ev(trip, 4, "SEAT_RELEASED", [1]),
                                ev(trip, 5, "SEAT_HELD", [3], wagon=7, cls="П")])
    assert r == ["applied"] * 5
    d = coll.find_one({"_id": trip})
    assert d["by_class"] == {"К": 34, "П": 53} and d["by_wagon"] == {"5": 34, "7": 53}
    assert d["seats"] == {"5": {"14": "SOLD", "15": "SOLD"}, "7": {"3": "HELD"}}
    assert d["recent_event_ids"] == [1, 2, 3, 4, 5]
    assert d["updated_at"] == datetime.fromtimestamp(1_800_000_000, timezone.utc)


def test_duplicate_does_not_change_counters(coll, trip):
    main.apply_batch(coll, [ev(trip, 10, "SEAT_HELD", [1, 2])])
    before = coll.find_one({"_id": trip})
    # повтор в окремій пачці (повторна публікація) і всередині однієї пачки
    assert main.apply_batch(coll, [ev(trip, 10, "SEAT_HELD", [1, 2])]) == ["duplicate"]
    assert main.apply_batch(coll, [ev(trip, 11, "SEAT_RELEASED", [1]),
                                   ev(trip, 11, "SEAT_RELEASED", [1])]) == ["applied", "duplicate"]
    d = coll.find_one({"_id": trip})
    assert d["by_class"]["К"] == before["by_class"]["К"] + 1
    assert d["recent_event_ids"] == [10, 11]


def test_filter_alone_blocks_duplicate(coll, trip):
    """Навіть якщо попереднє читання recent_event_ids застаріло, фільтр updateOne не дає застосувати двічі."""
    upd = main.update_for(ev(trip, 20, "SEAT_HELD", [5]))
    for _ in range(2):
        coll.update_one({"_id": trip, "recent_event_ids": {"$ne": 20}}, upd)
    assert coll.find_one({"_id": trip})["by_wagon"]["5"] == 35


def test_unknown_trip_not_created(coll):
    t = random.randint(10**12, 10**13)
    assert main.apply_batch(coll, [ev(t, 1, "SEAT_HELD", [1])]) == ["unknown_trip"]
    assert coll.find_one({"_id": t}) is None


def test_recent_ids_capped(coll, trip):
    coll.update_one({"_id": trip}, {"$set": {"recent_event_ids": list(range(1000, 2000))}})
    main.apply_batch(coll, [ev(trip, 5000, "SEAT_HELD", [9])])
    ids = coll.find_one({"_id": trip})["recent_event_ids"]
    assert len(ids) == 1000 and ids[-1] == 5000 and ids[0] == 1001


def test_decode_json_and_proto(trip):
    e = ev(trip, 7, "SEAT_RELEASED", [3, 4])
    e["reason"] = "RELEASE_EXPIRED"
    assert main.decode(json.dumps(e).encode(), "application/json") == e
    msg = pb.SeatEvent(event_id=7, type=pb.SEAT_RELEASED, trip_id=trip, wagon_no=5, seats=[3, 4],
                       seat_class="К", hold_id="h", reason=pb.RELEASE_EXPIRED,
                       occurred_at_ms=1_800_000_000_000, dc="dc-a")
    assert main.decode(msg.SerializeToString(), "application/x-protobuf") == e
