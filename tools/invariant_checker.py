#!/usr/bin/env python3
"""Invariant Checker v1 (PLAN.md розділ 4, Р1): SQL-перевірки стану бронювань.

Запити сумісні з Citus (S7): без now(), агрегати з GROUP BY trip_id, підзапити й з'єднання
лише між colocated-таблицями з рівністю за trip_id.

Використання:
    PG_ADDR=127.0.0.1:15432 python3 tools/invariant_checker.py [--trips 129,229] [--samples 5] [--k6-log FILE]

--k6-log (S10): звірка квитків, які отримав k6 (рядки "TICKET <trip> <ticket> <order>" у --console-output),
з таблицею tickets в обидва боки:
  * квиток з логу k6, якого немає в tickets або він не ACTIVE;
  * ACTIVE квиток рейсів прогону, створений після RUN_START, якого немає в лозі k6.
    Якщо k6 почав оплату цього order_id (PAY_START), але не отримав відповіді (PAY_UNKNOWN: таймаут після
    повторів; або ітерацію перервав кінець тесту), це не розбіжність, а "невідомий результат" (окремо).
    Квиток order-а, на який k6 отримав 402 / 410 (PAY_END), розбіжність.
Код виходу: 0, якщо порушень і розбіжностей немає; 1, якщо є; 2 при помилці підключення або логу.
"""
import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone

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


K6_RUN = re.compile(r"RUN_START (\d+) trips=([\d,]*)")
K6_END = re.compile(r"RUN_END (\d+)")
K6_TICKET = re.compile(r"TICKET (\d+) ([0-9a-f-]{36}) ([0-9a-f-]{36})")
K6_UNKNOWN = re.compile(r"PAY_UNKNOWN (\d+) ([0-9a-f-]{36})")
K6_PAY_START = re.compile(r"PAY_START (\d+) ([0-9a-f-]{36})")
K6_PAY_END = re.compile(r"PAY_END (\d+) ([0-9a-f-]{36})")   # 402 / 410: квитка бути не повинно
# Вікно: від RUN_START (setup, до першої ітерації; запас на годинники) до моменту перевірки. Верхньої межі
# за RUN_END немає: під перевантаженням Booking API завершує оплати ще десятки секунд після того, як k6
# перестав чекати (S10), і такі квитки мають PAY_START у лозі. Інший прогін на тих самих рейсах після цього
# дасть хибні "відсутні в лозі".
MARGIN_BEFORE = timedelta(seconds=2)


def parse_k6_log(path: str) -> dict:
    out = {"start": None, "end": None, "trips": set(), "tickets": {}, "unknown_orders": set(), "pay_started": set(), "pay_ended": set()}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if mt := K6_TICKET.search(line):
                out["tickets"][mt.group(2)] = (int(mt.group(1)), mt.group(3))
            elif me2 := K6_PAY_END.search(line):
                out["pay_ended"].add(me2.group(2))
            elif mp := K6_PAY_START.search(line):
                out["pay_started"].add(mp.group(2))
            elif mu := K6_UNKNOWN.search(line):
                out["unknown_orders"].add(mu.group(2))
            elif mr := K6_RUN.search(line):   # k6 дописує в --console-output: беремо лише останній прогін
                out.update(tickets={}, unknown_orders=set(), pay_started=set(), pay_ended=set(), end=None)
                out["start"] = int(mr.group(1))
                out["trips"] = {int(x) for x in mr.group(2).split(",") if x}
            elif me := K6_END.search(line):
                out["end"] = int(me.group(1))
    return out


def reconcile(conn, log: dict, samples: int) -> int:
    """Звірка квитків з логу k6 з tickets. Повертає кількість розбіжностей."""
    tickets = log["tickets"]
    trips = sorted(log["trips"] | {t for t, _ in tickets.values()})
    ms = lambda x: datetime.fromtimestamp(x / 1000, timezone.utc)
    start = ms(log["start"]) - MARGIN_BEFORE
    end = datetime.now(timezone.utc)
    # trip_id = ANY(...) дає Citus pruning по шардах
    db = {str(r["ticket_id"]): r for r in conn.execute(
        """SELECT trip_id, ticket_id, order_id, status::text AS status, created_at FROM tickets
            WHERE trip_id = ANY(%(trips)s::bigint[])
              AND (ticket_id = ANY(%(ids)s::uuid[]) OR (created_at BETWEEN %(start)s AND %(end)s))""",
        {"trips": trips, "ids": list(tickets), "start": start, "end": end}).fetchall()}

    missing = [(t, tickets[t]) for t in tickets if t not in db]
    inactive = [(t, db[t]["status"]) for t in tickets if t in db and db[t]["status"] != "ACTIVE"]
    extra = [r for t, r in db.items() if t not in tickets and r["status"] == "ACTIVE" and start <= r["created_at"] <= end]
    # оплату почато, відповіді k6 не отримав: PAY_UNKNOWN або перервана ітерація (є PAY_START, немає TICKET)
    ticketed = {o for _, o in tickets.values()}
    no_answer = log["unknown_orders"] | (log["pay_started"] - ticketed - log["pay_ended"])
    unknown = [r for r in extra if str(r["order_id"]) in no_answer]
    extra = [r for r in extra if str(r["order_id"]) not in no_answer]

    print(f"Звірка з логом k6: {len(tickets)} квитків у лозі, рейсів {len(trips)}, "
          f"вікно {start:%H:%M:%S}..{end:%H:%M:%S} UTC, у tickets за вікном і id {len(db)}")
    for name, rows in (("квиток з логу k6 відсутній у tickets", missing),
                       ("квиток з логу k6 не ACTIVE", inactive),
                       ("ACTIVE квиток прогону відсутній у лозі k6", extra)):
        print(f"  [{'OK  ' if not rows else 'FAIL'}] {name}: {len(rows)}")
        for r in rows[:samples]:
            print(f"         {r}")
    print(f"  [INFO] оплат без відповіді в k6: {len(log['unknown_orders'])} PAY_UNKNOWN, "
          f"{len(no_answer - log['unknown_orders'])} перервано кінцем тесту; квитків з них у tickets: {len(unknown)} "
          f"(невідомий результат для клієнта, не розбіжність)")
    return len(missing) + len(inactive) + len(extra)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trips", help="лише ці trip_id через кому (за замовчуванням усі)")
    ap.add_argument("--samples", type=int, default=5, help="скільки порушень кожного типу друкувати")
    ap.add_argument("--k6-log", help="console-output k6 з рядками RUN_START / TICKET / PAY_UNKNOWN (S10)")
    args = ap.parse_args()
    k6 = None
    if args.k6_log:
        try:
            k6 = parse_k6_log(args.k6_log)
        except OSError as e:
            print(f"checker: не прочитав {args.k6_log}: {e}", file=sys.stderr)
            return 2
        if k6["start"] is None:
            print(f"checker: у {args.k6_log} немає RUN_START (setup k6 не відпрацював?)", file=sys.stderr)
            return 2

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

        if k6 is not None:
            total += reconcile(conn, k6, args.samples)

    print(f"Порушень: {total}")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
