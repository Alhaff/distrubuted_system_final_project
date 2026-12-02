"""Outbox Relay (Р3): переносить рядки outbox у топік seat-events (contracts/events.md).

Цикл (окремий потік, синхронні psycopg і librdkafka):
  1. Рейси з неопублікованими подіями: SELECT trip_id ... WHERE published_at IS NULL GROUP BY trip_id
     (multi-shard запит без блокувань, partial index outbox_unpublished на кожному шарді).
  2. Для кожного рейсу окрема транзакція:
       SELECT ... WHERE trip_id = $1 AND published_at IS NULL ORDER BY event_id FOR UPDATE SKIP LOCKED LIMIT n
       produce з ключем trip_id і заголовками content-type, event-id (acks=all), flush = чекаємо підтвердження
       UPDATE outbox SET published_at = $now WHERE trip_id = $1 AND event_id = ANY($2)
       COMMIT
     n = залишок RELAY_BATCH на цей цикл.

Чому по рейсах, а не один SELECT ... FOR UPDATE SKIP LOCKED LIMIT 500 на всю таблицю: Citus 14 не
виконує FOR UPDATE у multi-shard запиті ("could not run distributed query with FOR UPDATE/SHARE
commands", перевірено в S8). Із фільтром trip_id запит router (один шард), блокування і SKIP LOCKED
працюють як у звичайному PostgreSQL, а транзакція однієї шарди комітиться без 2PC. Порядок важливий
лише в межах trip_id (ключ і партиція), event_id різних рейсів однаково з різних послідовностей worker-ів.

Збій між produce і COMMIT дає повторну публікацію (at-least-once), Projector її відкидає за event_id.
Якщо flush не дочекався підтвердження всіх повідомлень, транзакція відкочується, рядки лишаються
неопублікованими, недоставлене з черги продюсера викидається (purge).

Змінні: DC_NAME, PG_ADDR (COORD_ADDR), PG_USER/PG_PASSWORD/PG_DB, KAFKA_ADDR,
        RELAY_BATCH (500), RELAY_POLL_S (0.2, пауза, коли нічого публікувати).
HTTP (/metrics, /healthz) на порту контейнера 8000, назовні RELAY_PORT.
"""
import asyncio
import logging
import os
import random
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import psycopg
from confluent_kafka import KafkaException, Producer
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import metrics as m

DC = m.DC
TOPIC = "seat-events"
BATCH = int(os.environ.get("RELAY_BATCH", "500"))
POLL_S = float(os.environ.get("RELAY_POLL_S", "0.2"))
FLUSH_TIMEOUT_S = 15.0
BACKLOG_EVERY_S = 1.0
log = logging.getLogger("outbox_relay")

TRIPS_SQL = "SELECT trip_id FROM outbox WHERE published_at IS NULL GROUP BY trip_id LIMIT 1000"
LOCK_SQL = """
SELECT trip_id, event_id, payload, content_type FROM outbox
 WHERE trip_id = %s AND published_at IS NULL
 ORDER BY event_id
 FOR UPDATE SKIP LOCKED
 LIMIT %s"""
MARK_SQL = "UPDATE outbox SET published_at = %s WHERE trip_id = %s AND event_id = ANY(%s)"
BACKLOG_SQL = "SELECT count(*) FROM outbox WHERE published_at IS NULL"


class PublishError(Exception):
    pass


def conninfo() -> str:
    host, _, port = os.environ.get("PG_ADDR", "localhost:15432").rpartition(":")
    return psycopg.conninfo.make_conninfo(
        host=host, port=port or "5432", user=os.environ.get("PG_USER", "uz"),
        password=os.environ.get("PG_PASSWORD", "uz"), dbname=os.environ.get("PG_DB", "uz"),
        application_name=f"relay-{DC}", connect_timeout=3)


def make_producer() -> Producer:
    return Producer({
        "bootstrap.servers": os.environ.get("KAFKA_ADDR", "localhost:19092"),
        "client.id": f"relay-{DC}",
        "acks": "all",
        "enable.idempotence": True,     # ретраї librdkafka не дублюють і не переставляють повідомлення
        "linger.ms": 2,
        "message.timeout.ms": int(FLUSH_TIMEOUT_S * 1000) - 1000,
    })


def clock() -> datetime:   # $now для SQL
    return datetime.now(timezone.utc)


def publish(producer, rows: list[tuple]) -> None:
    """Відправляє рядки й чекає підтвердження кожного (acks=all). Помилка = PublishError."""
    errors: list = []

    def on_delivery(err, _msg):
        if err is not None:
            errors.append(err)

    for trip_id, event_id, payload, content_type in rows:
        kw = dict(key=str(trip_id).encode(), value=bytes(payload), on_delivery=on_delivery,
                  headers=[("content-type", content_type.encode()), ("event-id", str(event_id).encode())])
        while True:
            try:
                producer.produce(TOPIC, **kw)
                break
            except BufferError:          # локальна черга продюсера повна
                producer.poll(0.05)
    left = producer.flush(FLUSH_TIMEOUT_S)
    if left or errors:
        producer.purge(in_queue=True)    # не доставляти пізніше те, що ми вважаємо неопублікованим
        producer.flush(0)
        raise PublishError(f"not acknowledged: {left} in queue, errors: {errors[:3]}")


def cycle(conn: psycopg.Connection, producer, now: datetime, batch: int = BATCH,
          only: list[int] | None = None) -> int:
    """Один цикл. Повертає кількість опублікованих подій. only: лише ці рейси (тести)."""
    trips = only if only is not None else [r[0] for r in conn.execute(TRIPS_SQL).fetchall()]
    random.shuffle(trips)     # якщо бюджету не вистачає на всі рейси, наступний цикл почне з інших
    done = 0
    for trip_id in trips:
        if done >= batch:
            break
        with conn.transaction():
            rows = conn.execute(LOCK_SQL, (trip_id, batch - done)).fetchall()
            if not rows:
                continue
            publish(producer, rows)
            conn.execute(MARK_SQL, (now, trip_id, [r[1] for r in rows]))
        done += len(rows)
        m.published_total.labels(DC).inc(len(rows))
    return done


def backlog(conn: psycopg.Connection) -> int:
    return conn.execute(BACKLOG_SQL).fetchone()[0]


def run(state: dict, stop: threading.Event) -> None:
    conn, producer, last_backlog = None, None, 0.0
    while not stop.is_set():
        t0 = time.perf_counter()
        n = 0
        try:
            if producer is None:
                producer = make_producer()
            if conn is None or conn.closed:
                conn = psycopg.connect(conninfo(), autocommit=True)
            n = cycle(conn, producer, clock())
            m.batch_seconds.labels(DC).observe(time.perf_counter() - t0)
            if time.monotonic() - last_backlog >= BACKLOG_EVERY_S:
                m.outbox_backlog.labels(DC).set(backlog(conn))
                last_backlog = time.monotonic()
            state["last_ok"] = time.time()
        except psycopg.Error as e:
            log.warning("pg: %s: %s", type(e).__name__, e)
            m.errors_total.labels(DC, "pg").inc()
            if conn is not None:
                conn.close()
            conn = None
            stop.wait(1)
        except (PublishError, KafkaException) as e:
            log.warning("kafka: %s", e)
            m.errors_total.labels(DC, "kafka").inc()
            stop.wait(1)
        if n == 0:
            stop.wait(POLL_S)
    if producer is not None:
        producer.flush(5)
    if conn is not None:
        conn.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO)
    app.state.status = {"last_ok": None}
    stop = threading.Event()
    worker = asyncio.get_running_loop().run_in_executor(None, run, app.state.status, stop)
    yield
    stop.set()
    await worker


app = FastAPI(title="UZ Outbox Relay", lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "dc": DC, "last_ok": app.state.status["last_ok"]}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
