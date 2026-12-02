"""Outbox Relay проти Citus (PG_ADDR, coordinator) з фейковим продюсером.

Кожен тест працює з власним рейсом (cycle(only=[trip])), тож чужі рядки outbox не зачіпаються.
make test-events ставить запущений relay ролі events на паузу.
"""
import os
import random
import threading
from datetime import datetime, timezone

import psycopg
import pytest

from app import main


class FakeProducer:
    def __init__(self, fail=False):
        self.sent, self.fail, self.purged = [], fail, False
        self.pending = []

    def produce(self, topic, key, value, on_delivery, headers):
        self.pending.append((topic, key, value, dict(headers), on_delivery))

    def poll(self, _t):
        return 0

    def flush(self, _t):
        for topic, key, value, headers, cb in self.pending:
            if self.fail:
                cb("broker down", None)
            else:
                self.sent.append((topic, key, value, headers))
                cb(None, None)
        self.pending = []
        return 0

    def purge(self, in_queue=True):
        self.purged = True


@pytest.fixture
def conn():
    with psycopg.connect(main.conninfo(), autocommit=True) as c:
        yield c


@pytest.fixture
def trip(conn):
    t = random.randint(10**12, 10**13)
    now = datetime.now(timezone.utc)
    for eid in range(1, 8):
        conn.execute(
            "INSERT INTO outbox (trip_id, event_id, type, payload, content_type, created_at) "
            "VALUES (%s, %s, 'SeatHeld', %s, 'application/json', %s)",
            (t, eid, f'{{"event_id": {eid}}}'.encode(), now))
    yield t
    conn.execute("DELETE FROM outbox WHERE trip_id = %s", (t,))


def unpublished(conn, trip):
    return [r[0] for r in conn.execute(
        "SELECT event_id FROM outbox WHERE trip_id = %s AND published_at IS NULL ORDER BY event_id", (trip,))]


def test_publish_marks_rows(conn, trip):
    p = FakeProducer()
    now = datetime.now(timezone.utc)
    assert main.cycle(conn, p, now, only=[trip]) == 7
    assert unpublished(conn, trip) == []
    assert [s[0] for s in p.sent] == ["seat-events"] * 7
    assert {s[1] for s in p.sent} == {str(trip).encode()}
    assert [int(s[3]["event-id"]) for s in p.sent] == list(range(1, 8))      # порядок event_id
    assert {s[3]["content-type"] for s in p.sent} == {b"application/json"}
    stamps = conn.execute("SELECT DISTINCT published_at FROM outbox WHERE trip_id = %s", (trip,)).fetchall()
    assert stamps == [(now,)]                                                   # $now застосунку
    assert main.cycle(conn, p, now, only=[trip]) == 0                          # повторно нічого


def test_batch_limit(conn, trip):
    p = FakeProducer()
    assert main.cycle(conn, p, datetime.now(timezone.utc), batch=3, only=[trip]) == 3
    assert unpublished(conn, trip) == [4, 5, 6, 7]


def test_broker_failure_rolls_back(conn, trip):
    p = FakeProducer(fail=True)
    with pytest.raises(main.PublishError):
        main.cycle(conn, p, datetime.now(timezone.utc), only=[trip])
    assert p.purged
    assert unpublished(conn, trip) == list(range(1, 8))


def test_skip_locked(conn, trip):
    """Рядки, заблоковані іншою копією relay, пропускаються, решта публікується."""
    locked, release = threading.Event(), threading.Event()

    def other():
        with psycopg.connect(main.conninfo()) as c2:
            c2.execute("SELECT 1 FROM outbox WHERE trip_id = %s AND event_id <= 3 FOR UPDATE", (trip,))
            locked.set()
            release.wait(10)

    th = threading.Thread(target=other)
    th.start()
    assert locked.wait(10)
    try:
        p = FakeProducer()
        assert main.cycle(conn, p, datetime.now(timezone.utc), only=[trip]) == 4
        assert unpublished(conn, trip) == [1, 2, 3]
    finally:
        release.set()
        th.join()
    assert main.cycle(conn, FakeProducer(), datetime.now(timezone.utc), only=[trip]) == 3


def test_distributed_for_update_is_rejected(conn):
    """Чому relay іде по рейсах: Citus не виконує FOR UPDATE у multi-shard запиті."""
    if not conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'citus'").fetchone():
        pytest.skip("не Citus")
    with pytest.raises(psycopg.errors.FeatureNotSupported):
        with conn.transaction():
            conn.execute("SELECT event_id FROM outbox WHERE published_at IS NULL "
                         "ORDER BY event_id FOR UPDATE SKIP LOCKED LIMIT 5")
