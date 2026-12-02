#!/usr/bin/env python3
"""Порівнює проєкцію availability у Mongo з seat_inventory у PG (S8).

Для кожного рейсу: вільні місця за вагонами і класами (FREE у seat_inventory проти by_wagon / by_class)
і стан не FREE місць (seat_inventory.status проти availability.seats). Проєкція відстає на лаг
Relay + Projector, тому при розбіжності повторює до WAIT_S секунд. Перед порівнянням чекає, поки
outbox спорожніє (published_at IS NULL = 0), і друкує, скільки це тривало.

    python3 tools/projection_check.py [--trips 129,229] [--all]

Змінні: PG_ADDR (coordinator, 127.0.0.1:35432), PG_USER/PG_PASSWORD/PG_DB,
        MONGO_RS_MEMBERS (адреси членів rs0 з хоста; читаємо з PRIMARY), MONGO_DB (uz),
        HOT_TRIPS (129,229,329,429,529,829,929), WAIT_S (30).
Код виходу 0, якщо все збігається, 1 інакше.
"""
import argparse
import os
import sys
import time

import psycopg
import pymongo

sys.path.insert(0, os.path.dirname(__file__))
from mongo_primary import find_primary, members_from_env  # noqa: E402

PG_SQL = """
SELECT trip_id, wagon_no, seat_no, seat_class, status::text FROM seat_inventory
 WHERE trip_id = ANY(%s)"""


def pg_conn():
    host, _, port = os.environ.get("PG_ADDR", "127.0.0.1:35432").rpartition(":")
    return psycopg.connect(host=host, port=port, user=os.environ.get("PG_USER", "uz"),
                           password=os.environ.get("PG_PASSWORD", "uz"),
                           dbname=os.environ.get("PG_DB", "uz"), autocommit=True,
                           application_name="projection_check")


def pg_state(conn, trips: list[int]) -> dict:
    out: dict = {}
    for trip, wagon, seat, cls, status in conn.execute(PG_SQL, (trips,)):
        t = out.setdefault(trip, {"by_class": {}, "by_wagon": {}, "seats": {}})
        t["by_class"].setdefault(cls, 0)
        t["by_wagon"].setdefault(str(wagon), 0)
        if status == "FREE":
            t["by_class"][cls] += 1
            t["by_wagon"][str(wagon)] += 1
        else:
            t["seats"].setdefault(str(wagon), {})[str(seat)] = status
    return out


def mongo_state(db, trips: list[int]) -> dict:
    return {d["_id"]: {"by_class": d.get("by_class", {}), "by_wagon": d.get("by_wagon", {}),
                       "seats": {w: s for w, s in d.get("seats", {}).items() if s}}
            for d in db.availability.find({"_id": {"$in": trips}}, {"recent_event_ids": 0})}


def diff(pg: dict, mg: dict) -> list[str]:
    errs = []
    for trip in sorted(pg):
        p, m = pg[trip], mg.get(trip)
        if m is None:
            errs.append(f"{trip}: немає документа availability")
            continue
        for k in ("by_class", "by_wagon"):
            for key in sorted(set(p[k]) | set(m[k])):
                if p[k].get(key, 0) != m[k].get(key, 0):
                    errs.append(f"{trip} {k}[{key}]: PG {p[k].get(key, 0)} Mongo {m[k].get(key, 0)}")
        for w in sorted(set(p["seats"]) | set(m["seats"]), key=int):
            ps, ms = p["seats"].get(w, {}), m["seats"].get(w, {})
            bad = [s for s in set(ps) | set(ms) if ps.get(s, "FREE") != ms.get(s, "FREE")]
            if bad:
                s = sorted(bad, key=int)[0]
                errs.append(f"{trip} вагон {w}: {len(bad)} місць різняться, напр. {s}: "
                            f"PG {ps.get(s, 'FREE')} Mongo {ms.get(s, 'FREE')}")
    return errs


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trips", default=os.environ.get("HOT_TRIPS", "129,229,329,429,529,829,929"))
    ap.add_argument("--all", action="store_true", help="усі рейси з availability")
    args = ap.parse_args()
    wait_s = float(os.environ.get("WAIT_S", "30"))

    primary = find_primary(members_from_env())
    if primary is None:
        sys.exit("projection_check: PRIMARY rs0 не знайдено")
    db = pymongo.MongoClient(primary, directConnection=True)[os.environ.get("MONGO_DB", "uz")]
    trips = (sorted(d["_id"] for d in db.availability.find({}, {"_id": 1})) if args.all
             else [int(t) for t in args.trips.split(",")])

    t0 = time.time()
    with pg_conn() as conn:
        while True:
            backlog = conn.execute("SELECT count(*) FROM outbox WHERE published_at IS NULL").fetchone()[0]
            if backlog == 0 or time.time() - t0 > wait_s:
                break
            time.sleep(0.5)
        print(f"outbox backlog {backlog} (чекали {time.time() - t0:.1f} с)")
        while True:
            errs = diff(pg_state(conn, trips), mongo_state(db, trips))
            if not errs or time.time() - t0 > wait_s:
                break
            time.sleep(1)
    free = sum(v for t in mongo_state(db, trips).values() for v in t["by_class"].values())
    if errs:
        print(f"projection_check: {len(errs)} розбіжностей у {len(trips)} рейсах (через {time.time() - t0:.1f} с):")
        for e in errs[:20]:
            print("  " + e)
        sys.exit(1)
    print(f"projection_check: {len(trips)} рейсів збігаються (вільних місць {free}), "
          f"за {time.time() - t0:.1f} с, Mongo PRIMARY {primary}")


if __name__ == "__main__":
    main()
