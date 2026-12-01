#!/usr/bin/env python3
"""Invariant Checker v1 (PLAN.md розділ 4, Р1): SQL-перевірки стану бронювань.

Запити сумісні з Citus (S6): без now(), агрегати з GROUP BY trip_id, підзапити й з'єднання
лише між colocated-таблицями з рівністю за trip_id.

Використання:
    PG_ADDR=127.0.0.1:15432 python3 tools/invariant_checker.py [--trips 129,229] [--samples 5]
Код виходу: 0, якщо порушень немає; 1, якщо є; 2 при помилці підключення.
"""
import argparse
import os
import sys

import psycopg
from psycopg.rows import dict_row

# (назва, SQL, що повертає кожен рядок порушення). %(trips)s: масив trip_id або NULL (усі рейси)
TRIP = "(%(trips)s::bigint[] IS NULL OR {t}.trip_id = ANY(%(trips)s::bigint[]))"

CHECKS = [
    ("місце з двома і більше ACTIVE квитками", f"""
        SELECT t.trip_id, t.wagon_no, t.seat_no, count(*) AS active_tickets
          FROM tickets t
         WHERE t.status = 'ACTIVE' AND {TRIP.format(t='t')}
         GROUP BY t.trip_id, t.wagon_no, t.seat_no
        HAVING count(*) > 1"""),

    ("SOLD або ACTIVE квитків більше за місткість рейсу", f"""
        SELECT s.trip_id, s.capacity, s.sold, coalesce(k.active, 0) AS active_tickets
          FROM (SELECT si.trip_id, count(*) AS capacity,
                       count(*) FILTER (WHERE si.status = 'SOLD') AS sold
                  FROM seat_inventory si
                 WHERE {TRIP.format(t='si')}
                 GROUP BY si.trip_id) s
          LEFT JOIN (SELECT t.trip_id, count(*) AS active
                       FROM tickets t
                      WHERE t.status = 'ACTIVE' AND {TRIP.format(t='t')}
                      GROUP BY t.trip_id) k ON k.trip_id = s.trip_id
         WHERE s.sold > s.capacity OR coalesce(k.active, 0) > s.capacity"""),

    ("SOLD-місце без ACTIVE квитка", f"""
        SELECT si.trip_id, si.wagon_no, si.seat_no
          FROM seat_inventory si
         WHERE si.status = 'SOLD' AND {TRIP.format(t='si')}
           AND NOT EXISTS (SELECT 1 FROM tickets t
                            WHERE t.trip_id = si.trip_id AND t.wagon_no = si.wagon_no
                              AND t.seat_no = si.seat_no AND t.status = 'ACTIVE')"""),

    ("ACTIVE квиток на місце, яке не SOLD", f"""
        SELECT t.trip_id, t.wagon_no, t.seat_no, t.ticket_id, si.status
          FROM tickets t
          JOIN seat_inventory si ON si.trip_id = t.trip_id AND si.wagon_no = t.wagon_no
                                AND si.seat_no = t.seat_no
         WHERE t.status = 'ACTIVE' AND si.status <> 'SOLD' AND {TRIP.format(t='t')}"""),

    ("SUCCEEDED-платіж без квитка і не REFUNDED", f"""
        SELECT p.trip_id, p.payment_id, p.order_id
          FROM payments p
         WHERE p.status = 'SUCCEEDED' AND {TRIP.format(t='p')}
           AND NOT EXISTS (SELECT 1 FROM tickets t
                            WHERE t.trip_id = p.trip_id AND t.order_id = p.order_id)"""),

    ("HELD-місце без ACTIVE hold, що його містить", f"""
        SELECT si.trip_id, si.wagon_no, si.seat_no, si.hold_id
          FROM seat_inventory si
         WHERE si.status = 'HELD' AND {TRIP.format(t='si')}
           AND NOT EXISTS (SELECT 1 FROM holds h
                            WHERE h.trip_id = si.trip_id AND h.hold_id = si.hold_id
                              AND h.status = 'ACTIVE' AND h.wagon_no = si.wagon_no
                              AND si.seat_no = ANY(h.seats))"""),
]

# Довідкові лічильники для зведення (не перевірки)
STATS = [
    ("місця", "SELECT status::text AS k, count(*) AS n FROM seat_inventory si "
              f"WHERE status <> 'FREE' AND {TRIP.format(t='si')} GROUP BY status"),
    ("holds", f"SELECT status::text AS k, count(*) AS n FROM holds h WHERE {TRIP.format(t='h')} GROUP BY status"),
    ("orders", f"SELECT status::text AS k, count(*) AS n FROM orders o WHERE {TRIP.format(t='o')} GROUP BY status"),
    ("payments", f"SELECT status::text AS k, count(*) AS n FROM payments p WHERE {TRIP.format(t='p')} GROUP BY status"),
    ("tickets", f"SELECT status::text AS k, count(*) AS n FROM tickets t WHERE {TRIP.format(t='t')} GROUP BY status"),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trips", help="лише ці trip_id через кому (за замовчуванням усі)")
    ap.add_argument("--samples", type=int, default=5, help="скільки порушень кожного типу друкувати")
    args = ap.parse_args()

    host, _, port = os.environ.get("PG_ADDR", "127.0.0.1:15432").partition(":")
    conninfo = psycopg.conninfo.make_conninfo(
        host=host, port=port or "5432", dbname=os.environ.get("PG_DB", "uz"),
        user=os.environ.get("PG_USER", "uz"), password=os.environ.get("PG_PASSWORD", "uz"),
        connect_timeout=5, application_name="invariant_checker")
    params = {"trips": [int(x) for x in args.trips.split(",")] if args.trips else None}

    try:
        conn = psycopg.connect(conninfo, row_factory=dict_row, autocommit=False)
    except psycopg.OperationalError as e:
        print(f"checker: немає з'єднання з PG {host}:{port}: {e}", file=sys.stderr)
        return 2

    total = 0
    with conn:
        # Один знімок на всі перевірки, лише читання
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        stats = []
        for name, sql in STATS:
            rows = conn.execute(sql, params).fetchall()
            stats.append(f"{name}: " + (", ".join(f"{r['k']} {r['n']}" for r in rows) or "0"))
        print("Invariant Checker v1, PG " + f"{host}:{port}" +
              (f", рейси {args.trips}" if args.trips else ", усі рейси"))
        for s in stats:
            print("  " + s)

        for name, sql in CHECKS:
            rows = conn.execute(sql, params).fetchall()
            total += len(rows)
            print(f"  [{'OK  ' if not rows else 'FAIL'}] {name}: {len(rows)}")
            for r in rows[:args.samples]:
                print("         " + ", ".join(f"{k}={v}" for k, v in r.items()))

    print(f"Порушень: {total}")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
