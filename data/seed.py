#!/usr/bin/env python3
"""Детермінований генератор даних UZ Booking (contracts/dataset.md, contracts/mongo.md).

Mongo: stations, trips, wagon_layouts, availability (усі місця вільні), wagon_inventory (E3, S8: інвентар для
INVENTORY_BACKEND=mongo, документ на вагон, усі місця FREE).
PostgreSQL: users, seat_inventory, seat_inventory_tw через COPY.

    python3 data/seed.py [--trips N] [--only pg|mongo] [--truncate]

--trips N   лише N рейсів: спершу гарячі (129, 229, 329, 429, 529), далі за зростанням trip_id.
            Генерація всіх потягів однакова за будь-якого N, тож id і розклад збігаються з повним seed.
--only      лише одне сховище.
--truncate  очистити перед заливкою (PG: усі таблиці бронювання; Mongo: п'ять колекцій).
            Без нього непорожні таблиці або колекції дають помилку.

Змінні оточення (contracts/roles.md):
    SEED (42), START_DATE (YYYY-MM-DD, за замовчуванням завтра за Києвом)
    PG_ADDR (127.0.0.1:15432), PG_USER, PG_PASSWORD, PG_DB (uz)
    MONGO_RS_MEMBERS (127.0.0.1:17017), MONGO_DB (uz),
    MONGO_DIRECT (1 = directConnection, потрібно з хоста: члени rs0 записані як host.containers.internal)
"""
import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

KYIV_TZ = ZoneInfo("Europe/Kyiv")
DAYS = 30
TRAINS = 100
USERS = 100_000
HOT_TRIPS = [129, 229, 329, 429, 529]

# Станції й маршрути з OpenStreetMap (© OpenStreetMap contributors, ODbL): знімок у data/osm/, його робить
# tools/osm_export.py. 50 головних станцій зберегли старі коди (KYIV, LVIV, ...), решта коди з транслітерації.
OSM_DIR = Path(__file__).resolve().parent / "osm"
STATIONS = [(s["code"], s["name"], s["lat"], s["lon"])
            for s in json.loads((OSM_DIR / "stations.json").read_text())["stations"]]
COORDS = {c: (la, lo) for c, _, la, lo in STATIONS}
SPEED_KMH = 70          # середня швидкість між зупинками
WINDING = 1.2           # колія довша за пряму між станціями
STOP_MIN = 3            # стоянка на проміжній станції
MIN_ROUTE_KM = 100      # коротші маршрути (приміські за суттю) не беремо


def km(a: str, b: str) -> float:
    (la1, lo1), (la2, lo2) = COORDS[a], COORDS[b]
    p = math.pi / 180
    h = math.sin((la2 - la1) * p / 2) ** 2 + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def in_crimea(code: str) -> bool:
    """Станції Криму лишаються в каталозі, але маршрутів через Крим УЗ зараз не має."""
    la, lo = COORDS[code]
    return la < 46.2 and 32.4 < lo < 36.7


# Маршрути далекого сполучення: без приміських, без Криму, від MIN_ROUTE_KM; однакові послідовності один раз
OSM_ROUTES = []
for _r in json.loads((OSM_DIR / "routes.json").read_text())["routes"]:
    _st = _r["stations"]
    if _r["passenger"] != "suburban" and (_r["passenger"] or len(_st) >= 3) and _st not in OSM_ROUTES \
            and not any(in_crimea(c) for c in _st) and sum(km(a, b) for a, b in zip(_st, _st[1:])) >= MIN_ROUTE_KM:
        OSM_ROUTES.append(_st)

# Перші потяги мають фіксовані популярні маршрути (гарячі рейси 1..5), решта з OSM_ROUTES
FIXED_ROUTES = [("KYIV", "LVIV"), ("KYIV", "ODESA"), ("KYIV", "KHARKIV"), ("LVIV", "KYIV"),
                ("KYIV", "DNIPRO"), ("ODESA", "KYIV"), ("KHARKIV", "KYIV"), ("LVIV", "ODESA"),
                ("KYIV", "UZHHOROD"), ("DNIPRO", "LVIV")]
# Склад потяга: (вагони, клас, layout_id, місць, ціна)
CONSIST = [(range(1, 2), "СВ", "sv_18", 18, 1800),
           (range(2, 7), "К", "kupe_36", 36, 900),
           (range(7, 16), "П", "plaz_54", 54, 450)]
WAGONS = [(w, cls, layout, seats, price) for ws, cls, layout, seats, price in CONSIST for w in ws]
SEATS_PER_TRIP = sum(s for *_, s, _ in WAGONS)
assert SEATS_PER_TRIP == 684


def layout_seats(layout_id: str) -> list[dict]:
    """Розкладка за dataset.md."""
    if layout_id == "sv_18":
        return [{"no": s, "berth": "нижнє", "compartment": (s - 1) // 2 + 1} for s in range(1, 19)]
    n = 36 if layout_id == "kupe_36" else 54
    out = []
    for s in range(1, n + 1):
        if s <= 36:
            comp = (s - 1) // 4 + 1
        else:   # бокові плацкарту: по 2 на відсік, відсіки 1..9
            comp = (s - 37) // 2 + 1
        out.append({"no": s, "berth": "нижнє" if s % 2 else "верхнє", "compartment": comp})
    return out


def wagon_layouts() -> list[dict]:
    types = {"sv_18": "СВ", "kupe_36": "К", "plaz_54": "П"}
    return [{"_id": lid, "type": t, "seats": layout_seats(lid)} for lid, t in types.items()]


def gen_trains(seed: int) -> list[dict]:
    """Розклад потягів. Один rng на весь генератор, порядок викликів фіксований.
    Потяги 1..10: FIXED_ROUTES, зупинки з найкоротшого маршруту OSM з тими самими кінцями (якщо є).
    Далі маршрути OSM у випадковому порядку; якщо їх забракне, випадкові пари кінцевих станцій OSM без зупинок.
    Тривалість з відстані: сума відрізків x WINDING / SPEED_KMH + STOP_MIN на кожну проміжну станцію."""
    rng = random.Random(seed)
    route_km = lambda r: sum(km(a, b) for a, b in zip(r, r[1:]))
    by_ends = {}
    for r in sorted(OSM_ROUTES, key=route_km):   # найкоротший маршрут з такими кінцями
        by_ends.setdefault((r[0], r[-1]), r)
    fixed = [by_ends.get(fr, list(fr)) for fr in FIXED_ROUTES]
    rest = [r for r in OSM_ROUTES if r not in fixed]
    rng.shuffle(rest)
    ends = sorted({c for r in OSM_ROUTES for c in (r[0], r[-1])})
    trains = []
    for train_id in range(1, TRAINS + 1):
        letter = rng.choice("КП")
        if train_id <= len(fixed):
            route = fixed[train_id - 1]
        elif rest:
            route = rest.pop()
        else:
            route = rng.sample(ends, 2)
        legs = [km(a, b) * WINDING / SPEED_KMH * 60 for a, b in zip(route, route[1:])]
        dep_min = rng.randint(0, 23 * 60 + 59)       # відправлення в межах доби, за Києвом
        trains.append({"train_id": train_id, "train_no": f"{train_id:03d}{letter}", "route": route,
                       "legs_min": [round(x) + (STOP_MIN if i else 0) for i, x in enumerate(legs)],
                       "dep_min": dep_min})
    return trains


def trip_doc(train: dict, day: int, start: date) -> dict:
    local_day = start + timedelta(days=day)
    dep = datetime.combine(local_day, dtime(), KYIV_TZ) + timedelta(minutes=train["dep_min"])
    route = train["route"]
    stops, t = [], dep
    for i, st in enumerate(route):
        if i:
            t += timedelta(minutes=max(train["legs_min"][i - 1], 5))
        stops.append({
            "station": st,
            "arr": None if i == 0 else (t - timedelta(minutes=0 if i == len(route) - 1 else STOP_MIN)).astimezone(timezone.utc),
            "dep": None if i == len(route) - 1 else t.astimezone(timezone.utc),
        })
    arr = t
    sale_opens = datetime.combine(start, dtime(8, 0), KYIV_TZ)
    return {
        "_id": train["train_id"] * 100 + day,
        "train_id": train["train_id"], "train_no": train["train_no"],
        "from": route[0], "to": route[-1], "stops": stops,
        "departure": dep.astimezone(timezone.utc), "arrival": arr.astimezone(timezone.utc),
        "date": local_day.isoformat(),
        "sale_opens_at": sale_opens.astimezone(timezone.utc),
        "wagons": [{"no": w, "type": cls, "layout_id": lid, "price_uah": price}
                   for w, cls, lid, _, price in WAGONS],
    }


def availability_doc(trip_id: int, now: datetime) -> dict:
    by_class: dict[str, int] = {}
    for _, cls, _, seats, _ in WAGONS:
        by_class[cls] = by_class.get(cls, 0) + seats
    return {"_id": trip_id, "by_class": by_class,
            "by_wagon": {str(w): seats for w, _, _, seats, _ in WAGONS},
            "seats": {}, "updated_at": now, "recent_event_ids": []}


def wagon_inventory_docs(trip_ids: list[int]):
    """wagon_inventory (mongo.md): документ на вагон, пачками для insert_many."""
    buf = []
    for t in trip_ids:
        for w, cls, _, seats, _ in WAGONS:
            buf.append({"_id": f"{t}:{w}", "trip_id": t, "wagon_no": w, "type": cls, "version": 0,
                        "seats": [{"no": n, "status": "FREE", "hold_id": None, "hold_until": None}
                                  for n in range(1, seats + 1)]})
            if len(buf) >= 5000:
                yield buf
                buf = []
    if buf:
        yield buf


def select_trips(n: int | None) -> list[int]:
    all_ids = [t * 100 + d for t in range(1, TRAINS + 1) for d in range(DAYS)]
    if n is None or n >= len(all_ids):
        return all_ids
    rest = [t for t in all_ids if t not in HOT_TRIPS]
    return sorted((HOT_TRIPS + rest)[:n])


# --------------------------------------------------------------------- етапи
class Timer:
    def __init__(self):
        self.t0 = time.perf_counter()

    def stage(self, name: str, fn, *a):
        t = time.perf_counter()
        r = fn(*a)
        print(f"  {name:<28} {time.perf_counter() - t:7.2f} с", flush=True)
        return r


def mongo_db():
    from pymongo import MongoClient
    members = os.environ.get("MONGO_RS_MEMBERS", "127.0.0.1:17017")
    opts = "directConnection=true" if os.environ.get("MONGO_DIRECT", "1") == "1" else "replicaSet=rs0"
    client = MongoClient(f"mongodb://{members}/?{opts}&w=majority", serverSelectionTimeoutMS=5000)
    return client[os.environ.get("MONGO_DB", "uz")]


MONGO_COLLECTIONS = ["stations", "trips", "wagon_layouts", "availability", "wagon_inventory"]


def seed_mongo(timer: Timer, trips: list[dict], truncate: bool):
    db = mongo_db()
    if truncate:
        timer.stage("mongo: drop", lambda: [db.drop_collection(c) for c in MONGO_COLLECTIONS])
    else:
        busy = [c for c in MONGO_COLLECTIONS if db[c].estimated_document_count()]
        if busy:
            sys.exit(f"Mongo: колекції {busy} непорожні, запусти з --truncate")
    now = datetime.now(timezone.utc)
    timer.stage("mongo: stations", db.stations.insert_many,
                [{"_id": i, "name": n, "geo": {"lat": la, "lon": lo}} for i, n, la, lo in STATIONS])
    timer.stage("mongo: wagon_layouts", db.wagon_layouts.insert_many, wagon_layouts())
    timer.stage(f"mongo: trips ({len(trips)})", db.trips.insert_many, trips, False)
    timer.stage("mongo: availability", db.availability.insert_many,
                [availability_doc(t["_id"], now) for t in trips], False)
    timer.stage(f"mongo: wagon_inventory ({len(trips) * len(WAGONS)})",
                lambda: [db.wagon_inventory.insert_many(b, ordered=False)
                         for b in wagon_inventory_docs([t["_id"] for t in trips])])
    timer.stage("mongo: indexes", db.trips.create_index, [("from", 1), ("to", 1), ("date", 1)])


PG_TABLES = ["users", "seat_inventory", "seat_inventory_tw", "holds", "orders", "payments",
             "tickets", "outbox", "holds_tw", "orders_tw", "outbox_tw"]   # *_tw: db/trip_wagon.sql (S6)


def pg_conn():
    import psycopg
    host, _, port = os.environ.get("PG_ADDR", "127.0.0.1:15432").rpartition(":")
    return psycopg.connect(host=host, port=port, user=os.environ.get("PG_USER", "uz"),
                           password=os.environ.get("PG_PASSWORD", "uz"),
                           dbname=os.environ.get("PG_DB", "uz"), application_name="seed")


def copy_rows(conn, sql: str, chunks):
    with conn.cursor() as cur, cur.copy(sql) as cp:
        for chunk in chunks:
            cp.write(chunk)


def seat_chunks(trip_ids: list[int], tw: bool, per_chunk: int = 50):
    # шаблон рядків одного рейсу без trip_id: wagon, seat, class, price
    tmpl = [(w, s, cls, price) for w, cls, _, seats, price in WAGONS for s in range(1, seats + 1)]
    for i in range(0, len(trip_ids), per_chunk):
        buf = []
        for t in trip_ids[i:i + per_chunk]:
            if tw:
                buf.extend(f"{t * 32 + w}\t{t}\t{w}\t{s}\t{c}\t{p}\n" for w, s, c, p in tmpl)
            else:
                buf.extend(f"{t}\t{w}\t{s}\t{c}\t{p}\n" for w, s, c, p in tmpl)
        yield "".join(buf).encode()


def user_chunks(start: date):
    created = datetime.combine(start - timedelta(days=365), dtime(), timezone.utc).isoformat()
    step = 10_000
    for i in range(1, USERS + 1, step):
        yield "".join(f"{u}\tКористувач {u}\t{created}\n"
                      for u in range(i, min(i + step, USERS + 1))).encode()


def seed_pg(timer: Timer, trip_ids: list[int], start: date, truncate: bool):
    with pg_conn() as conn:
        if truncate:
            timer.stage("pg: truncate", conn.execute, f"TRUNCATE {', '.join(PG_TABLES)}")
            conn.commit()
        else:
            busy = [t for t in PG_TABLES[:3]
                    if conn.execute(f"SELECT EXISTS (SELECT 1 FROM {t})").fetchone()[0]]
            if busy:
                sys.exit(f"PG: таблиці {busy} непорожні, запусти з --truncate")
        timer.stage("pg: users", copy_rows, conn,
                    "COPY users (user_id, name, created_at) FROM STDIN", user_chunks(start))
        timer.stage(f"pg: seat_inventory ({len(trip_ids) * SEATS_PER_TRIP})", copy_rows, conn,
                    "COPY seat_inventory (trip_id, wagon_no, seat_no, seat_class, price_uah) FROM STDIN",
                    seat_chunks(trip_ids, tw=False))
        timer.stage("pg: seat_inventory_tw", copy_rows, conn,
                    "COPY seat_inventory_tw (trip_wagon, trip_id, wagon_no, seat_no, seat_class, price_uah)"
                    " FROM STDIN", seat_chunks(trip_ids, tw=True))
        timer.stage("pg: commit", conn.commit)
        conn.autocommit = True
        timer.stage("pg: analyze", conn.execute, "ANALYZE users, seat_inventory, seat_inventory_tw")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trips", type=int, help="лише N рейсів (гарячі першими)")
    ap.add_argument("--only", choices=["pg", "mongo"])
    ap.add_argument("--truncate", action="store_true")
    args = ap.parse_args(argv)

    seed = int(os.environ.get("SEED", "42"))
    start_env = os.environ.get("START_DATE")
    start = date.fromisoformat(start_env) if start_env else datetime.now(KYIV_TZ).date() + timedelta(days=1)

    trip_ids = select_trips(args.trips)
    print(f"seed: SEED={seed} START_DATE={start} рейсів {len(trip_ids)} "
          f"місць {len(trip_ids) * SEATS_PER_TRIP}", flush=True)
    timer = Timer()
    trains = timer.stage("генерація розкладу", gen_trains, seed)
    by_id = {t["train_id"]: t for t in trains}
    trips = [trip_doc(by_id[t // 100], t % 100, start) for t in trip_ids]

    if args.only in (None, "mongo"):
        seed_mongo(timer, trips, args.truncate)
    if args.only in (None, "pg"):
        seed_pg(timer, trip_ids, start, args.truncate)
    print(f"seed: готово за {time.perf_counter() - timer.t0:.1f} с", flush=True)


if __name__ == "__main__":
    main()
