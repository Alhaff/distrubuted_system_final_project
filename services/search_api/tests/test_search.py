import asyncio
import re

from app import metrics as m

DC = m.DC


def cache(result: str) -> float:
    return m.cache_total.labels(DC, result)._value.get()


async def test_search_kyiv_lviv(client):
    r = await client.get("/api/search", params={"from": "KYIV", "to": "LVIV", "date": "2027-01-30"})
    assert r.status_code == 200
    trips = r.json()["trips"]
    assert [t["trip_id"] for t in trips] == [129]
    t = trips[0]
    assert t["train_no"].startswith("001") and t["from"] == "KYIV" and t["to"] == "LVIV"
    assert t["free_by_class"] == {"П": 486, "К": 180, "СВ": 18}
    assert t["departure"] < t["arrival"]


async def test_search_day0_and_class_filter(client):
    p = {"from": "kyiv", "to": "lviv", "date": "2027-01-01"}
    r = await client.get("/api/search", params=p)
    assert [t["trip_id"] for t in r.json()["trips"]] == [100]
    r = await client.get("/api/search", params={**p, "seat_class": "СВ"})
    assert len(r.json()["trips"]) == 1
    r = await client.get("/api/search", params={"from": "LVIV", "to": "KYIV", "date": "2027-01-01"})
    assert r.json() == {"trips": []}   # потяг 4 не потрапив у малий seed


async def test_search_validation(client):
    r = await client.get("/api/search", params={"from": "KYIV", "to": "LVIV"})
    assert r.status_code == 400 and r.json()["code"] == "VALIDATION_ERROR"
    r = await client.get("/api/search", params={"from": "KYIV", "to": "LVIV", "date": "2027-01-01",
                                                "seat_class": "X"})
    assert r.status_code == 400


async def test_trip_details(client):
    r = await client.get("/api/trips/129")
    assert r.status_code == 200
    d = r.json()
    assert d["trip_id"] == 129 and len(d["wagons"]) == 15
    assert d["wagons"][0] == {"no": 1, "type": "СВ", "layout_id": "sv_18", "free": 18}
    assert d["wagons"][4] == {"no": 5, "type": "К", "layout_id": "kupe_36", "free": 36}
    assert sum(w["free"] for w in d["wagons"]) == 684
    assert (await client.get("/api/trips/999999")).status_code == 404


async def test_wagon_seats(client):
    r = await client.get("/api/trips/129/wagons/5/seats")
    assert r.status_code == 200
    d = r.json()
    assert d["type"] == "К" and len(d["seats"]) == 36
    assert d["seats"][0] == {"no": 1, "berth": "нижнє", "compartment": 1, "price_uah": 900, "status": "FREE"}
    assert d["seats"][3]["berth"] == "верхнє" and d["seats"][4]["compartment"] == 2
    assert all(s["status"] == "FREE" for s in d["seats"])
    plaz = (await client.get("/api/trips/129/wagons/10/seats")).json()["seats"]
    assert len(plaz) == 54 and plaz[36]["compartment"] == 1 and plaz[53]["compartment"] == 9
    assert (await client.get("/api/trips/129/wagons/20/seats")).status_code == 404
    assert (await client.get("/api/trips/129/wagons/40/seats")).status_code == 400


async def test_cache_hit_and_ttl(client, mdb):
    """Повтор у межах TTL дає hit і застарілий стан; після TTL видно зміну проєкції."""
    await asyncio.sleep(1.1)
    url = "/api/trips/229/wagons/5/seats"
    miss0, hit0 = cache("miss"), cache("hit")
    await client.get(url)
    assert cache("miss") == miss0 + 1
    mdb.availability.update_one({"_id": 229}, {"$set": {"seats.5.14": "HELD", "seats.5.15": "SOLD"},
                                               "$inc": {"by_class.К": -2, "by_wagon.5": -2}})
    try:
        stale = (await client.get(url)).json()
        assert cache("hit") == hit0 + 1
        assert stale["seats"][13]["status"] == "FREE"
        await asyncio.sleep(1.1)
        fresh = (await client.get(url)).json()
        assert fresh["seats"][13]["status"] == "HELD" and fresh["seats"][14]["status"] == "SOLD"
        d = (await client.get("/api/trips/229")).json()
        assert d["free_by_class"]["К"] == 178 and d["wagons"][4]["free"] == 34
    finally:
        mdb.availability.update_one({"_id": 229}, {"$set": {"seats": {}},
                                                   "$inc": {"by_class.К": 2, "by_wagon.5": 2}})


async def test_metrics(client):
    await client.get("/api/trips/129")
    text = (await client.get("/metrics")).text
    assert re.search(r'search_cache_total\{dc="[^"]+",result="(hit|miss)"\}', text)
    assert 'search_mongo_seconds_bucket{dc=' in text and 'op="trip"' in text
    assert 'http_requests_total{code="200",dc=' in text or 'route="/api/trips/{trip_id}"' in text
