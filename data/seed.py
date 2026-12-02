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
import os
import random
import sys
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

KYIV_TZ = ZoneInfo("Europe/Kyiv")
DAYS = 30
TRAINS = 100
USERS = 100_000
HOT_TRIPS = [129, 229, 329, 429, 529]

# _id, назва, широта, довгота
STATIONS = [
    ("KYIV", "Київ-Пасажирський", 50.44, 30.49), ("LVIV", "Львів", 49.84, 23.99),
    ("ODESA", "Одеса-Головна", 46.47, 30.74), ("KHARKIV", "Харків-Пасажирський", 49.99, 36.21),
    ("DNIPRO", "Дніпро-Головний", 48.48, 35.01), ("ZAPORIZHZHIA", "Запоріжжя-1", 47.83, 35.17),
    ("VINNYTSIA", "Вінниця", 49.23, 28.47), ("KHMELNYTSKYI", "Хмельницький", 49.42, 26.98),
    ("TERNOPIL", "Тернопіль", 49.55, 25.59), ("IVANO_FRANKIVSK", "Івано-Франківськ", 48.92, 24.71),
    ("UZHHOROD", "Ужгород", 48.62, 22.29), ("CHERNIVTSI", "Чернівці", 48.27, 25.94),
    ("RIVNE", "Рівне", 50.62, 26.25), ("LUTSK", "Луцьк", 50.75, 25.34),
    ("ZHYTOMYR", "Житомир", 50.25, 28.66), ("CHERNIHIV", "Чернігів", 51.49, 31.29),
    ("SUMY", "Суми", 50.91, 34.80), ("POLTAVA", "Полтава-Київська", 49.59, 34.55),
    ("KREMENCHUK", "Кременчук", 49.07, 33.42), ("CHERKASY", "Черкаси", 49.44, 32.06),
    ("KROPYVNYTSKYI", "Кропивницький", 48.51, 32.26), ("MYKOLAIV", "Миколаїв", 46.97, 32.00),
    ("KHERSON", "Херсон", 46.64, 32.61), ("KRYVYI_RIH", "Кривий Ріг-Головний", 47.91, 33.39),
    ("KAMIANSKE", "Кам'янське", 48.51, 34.61), ("NIKOPOL", "Нікополь", 47.57, 34.40),
    ("MUKACHEVO", "Мукачево", 48.44, 22.72), ("KOLOMYIA", "Коломия", 48.53, 25.04),
    ("DROHOBYCH", "Дрогобич", 49.35, 23.50), ("STRYI", "Стрий", 49.26, 23.85),
    ("KOVEL", "Ковель", 51.21, 24.71), ("SARNY", "Сарни", 51.34, 26.60),
    ("KOROSTEN", "Коростень", 50.95, 28.64), ("BERDYCHIV", "Бердичів", 49.89, 28.60),
    ("KOZIATYN", "Козятин-1", 49.71, 28.83), ("FASTIV", "Фастів-1", 50.08, 29.92),
    ("BILA_TSERKVA", "Біла Церква", 49.80, 30.11), ("UMAN", "Умань", 48.75, 30.22),
    ("ZHMERYNKA", "Жмеринка", 49.04, 28.11), ("PODILSK", "Подільськ", 47.75, 29.53),
    ("KONOTOP", "Конотоп", 51.24, 33.20), ("NIZHYN", "Ніжин", 51.05, 31.89),
    ("PRYLUKY", "Прилуки", 50.59, 32.39), ("LUBNY", "Лубни", 50.02, 33.00),
    ("MYRHOROD", "Миргород", 49.97, 33.61), ("LOZOVA", "Лозова", 48.89, 36.32),
    ("PAVLOHRAD", "Павлоград", 48.53, 35.87), ("IZIUM", "Ізюм", 49.21, 37.26),
    ("KUPIANSK", "Куп'янськ", 49.71, 37.62), ("SHEPETIVKA", "Шепетівка", 50.18, 27.06),
]
assert len(STATIONS) == 50

# Перші потяги мають фіксовані популярні маршрути (гарячі рейси 1..5), решта випадкові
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
    """Розклад потягів. Один rng на весь генератор, порядок викликів фіксований."""
    rng = random.Random(seed)
    ids = [s[0] for s in STATIONS]
    trains = []
    for train_id in range(1, TRAINS + 1):
        letter = rng.choice("КП")
        if train_id <= len(FIXED_ROUTES):
            frm, to = FIXED_ROUTES[train_id - 1]
        else:
            frm, to = rng.sample(ids, 2)
        middle = [s for s in ids if s not in (frm, to)]
        stops = rng.sample(middle, rng.randint(0, 4))
        dep_min = rng.randint(0, 23 * 60 + 59)       # відправлення в межах доби, за Києвом
        dur_min = rng.randint(4 * 60, 14 * 60)
        trains.append({"train_id": train_id, "train_no": f"{train_id:03d}{letter}", "from": frm,
                       "to": to, "stops": stops, "dep_min": dep_min, "dur_min": dur_min})
    return trains


def trip_doc(train: dict, day: int, start: date) -> dict:
    local_day = start + timedelta(days=day)
    dep = datetime.combine(local_day, dtime(), KYIV_TZ) + timedelta(minutes=train["dep_min"])
    arr = dep + timedelta(minutes=train["dur_min"])
    route = [train["from"], *train["stops"], train["to"]]
    leg = timedelta(minutes=train["dur_min"]) / (len(route) - 1)
    stops = []
    for i, st in enumerate(route):
        t = dep + leg * i
        stops.append({
            "station": st,
            "arr": None if i == 0 else t.astimezone(timezone.utc),
            "dep": None if i == len(route) - 1 else (t + timedelta(minutes=0 if i == 0 else 2)).astimezone(timezone.utc),
        })
    sale_opens = datetime.combine(start, dtime(8, 0), KYIV_TZ)
    return {
        "_id": train["train_id"] * 100 + day,
        "train_id": train["train_id"], "train_no": train["train_no"],
        "from": train["from"], "to": train["to"], "stops": stops,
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
