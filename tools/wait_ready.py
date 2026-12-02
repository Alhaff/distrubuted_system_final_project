#!/usr/bin/env python3
"""Чекає, поки PG (PG_ADDR) приймає з'єднання, а в rs0 з'явиться PRIMARY (MONGO_RS_MEMBERS, S9: будь-який член).

S7: PG готовий, коли coord-init закінчив: остання дія init робить book_refund розподіленою функцією Citus.

Після make reset rs.initiate робить healthcheck контейнера mongo, тому seed одразу після reset
падав з NotWritablePrimary. Таймаут WAIT_S (90 с), код виходу 1 при таймауті.
"""
import os
import sys
import time

import psycopg

deadline = time.time() + float(os.environ.get("WAIT_S", "90"))
host, _, port = os.environ.get("PG_ADDR", "127.0.0.1:15432").partition(":")
sys.path.insert(0, os.path.dirname(__file__))
from mongo_primary import find_primary, members_from_env  # noqa: E402

members = members_from_env()


READY_SQL = """
SELECT EXISTS (SELECT 1 FROM pg_dist_object
                WHERE objid = to_regprocedure('book_refund(bigint,uuid,timestamptz)')
                  AND distribution_argument_index IS NOT NULL)"""


def pg_ok() -> bool:
    try:
        with psycopg.connect(host=host, port=port, dbname=os.environ.get("PG_DB", "uz"),
                             user=os.environ.get("PG_USER", "uz"),
                             password=os.environ.get("PG_PASSWORD", "uz"), connect_timeout=2) as c:
            return bool(c.execute(READY_SQL).fetchone()[0])
    except psycopg.Error:
        return False


def mongo_ok() -> bool:
    return find_primary(members) is not None


t0 = time.time()
while True:
    pg, mg = pg_ok(), mongo_ok()
    if pg and mg:
        print(f"wait_ready: PG і Mongo PRIMARY готові за {time.time() - t0:.1f} с")
        sys.exit(0)
    if time.time() > deadline:
        print(f"wait_ready: таймаут (PG {pg}, Mongo PRIMARY {mg})", file=sys.stderr)
        sys.exit(1)
    time.sleep(1)
