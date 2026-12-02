"""Availability Projector (Р3): seat-events у Mongo availability (contracts/events.md, contracts/mongo.md).

Consumer group `availability-projector`, автокоміт вимкнено. Цикл (окремий потік):
  1. consume до PROJECTOR_BATCH повідомлень;
  2. для кожної події рівно один updateOne з фільтром { _id: trip_id, recent_event_ids: { $ne: event_id } },
     $inc by_class / by_wagon, $set / $unset seats, $push recent_event_ids з $slice -1000, $max updated_at.
     Операції пачки йдуть одним bulk_write(ordered=True) з writeConcern majority: це той самий набір
     updateOne по одному на подію, лише за один round trip, порядок у межах рейсу зберігається;
  3. DEL кешу Search API (search:<MONGO_DB>:avail:<trip_id>) у Redis кожного DC з edge;
  4. commit offset (синхронно). Збій до commit = повтор пачки, повтор відкидає фільтр recent_event_ids.

Мітка result у projector_applied_total рахується за recent_event_ids, прочитаними перед записом (одна
партиція = один споживач, тож між читанням і записом рейс ніхто інший не змінює); фільтр в updateOne
лишається гарантією, розбіжність з matched_count пишемо в лог і рахуємо як duplicate.
Документ availability не створюється (без upsert): події рейсу, якого немає в Mongo (тестові рейси),
рахуються як result=unknown_trip.

Змінні: DC_NAME, KAFKA_ADDR, MONGO_RS_MEMBERS, MONGO_DB (uz), MONGO_DIRECT (0),
        REDIS_ADDR (кома-список HOST:PORT, у events.yml EDGE_REDIS_ADDRS), PROJECTOR_BATCH (500).
HTTP (/metrics, /healthz) на порту контейнера 8000, назовні PROJECTOR_PORT.
"""
import asyncio
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import redis
from confluent_kafka import Consumer, KafkaError, KafkaException, TopicPartition
from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pymongo import MongoClient, UpdateOne
from pymongo.errors import PyMongoError
from pymongo.write_concern import WriteConcern

from common import booking_pb2 as pb

from . import metrics as m

DC = m.DC
TOPIC = "seat-events"
GROUP = "availability-projector"
MONGO_DB = os.environ.get("MONGO_DB", "uz")
CACHE_PREFIX = f"search:{MONGO_DB}:avail:"     # як у Search API
BATCH = int(os.environ.get("PROJECTOR_BATCH", "500"))
RECENT = 1000
LAG_EVERY_S = 1.0
log = logging.getLogger("availability_projector")


# --------------------------------------------------------------------- події
def decode(value: bytes, content_type: str) -> dict:
    """SeatEvent з JSON або Protobuf у dict з іменами enum як у JSON (events.md)."""
    if "protobuf" in content_type:
        e = pb.SeatEvent.FromString(value)
        return {"event_id": e.event_id, "type": pb.SeatEventType.Name(e.type), "trip_id": e.trip_id,
                "wagon_no": e.wagon_no, "seats": list(e.seats), "seat_class": e.seat_class,
                "hold_id": e.hold_id, "reason": pb.ReleaseReason.Name(e.reason),
                "occurred_at_ms": e.occurred_at_ms, "dc": e.dc}
    return json.loads(value)


def update_for(ev: dict) -> dict:
    """Оновлення документа availability для однієї події (mongo.md)."""
    n, w, cls = len(ev["seats"]), str(ev["wagon_no"]), ev["seat_class"]
    paths = [f"seats.{w}.{s}" for s in ev["seats"]]
    upd: dict = {
        "$push": {"recent_event_ids": {"$each": [ev["event_id"]], "$slice": -RECENT}},
        "$max": {"updated_at": datetime.fromtimestamp(ev["occurred_at_ms"] / 1000, timezone.utc)},
    }
    t = ev["type"]
    if t == "SEAT_HELD":
        upd["$inc"] = {f"by_class.{cls}": -n, f"by_wagon.{w}": -n}
        upd["$set"] = {p: "HELD" for p in paths}
    elif t == "SEAT_RELEASED":
        upd["$inc"] = {f"by_class.{cls}": n, f"by_wagon.{w}": n}
        upd["$unset"] = {p: "" for p in paths}
    elif t == "SEAT_SOLD":
        upd["$set"] = {p: "SOLD" for p in paths}
    else:
        raise ValueError(f"unknown event type {t}")
    return upd


def apply_batch(coll, events: list[dict]) -> list[str]:
    """Записує пачку подій у availability. Повертає result для кожної події."""
    trips = list({e["trip_id"] for e in events})
    seen = {d["_id"]: set(d.get("recent_event_ids", []))
            for d in coll.find({"_id": {"$in": trips}}, {"recent_event_ids": 1})}
    results, ops = [], []
    for ev in events:
        ids = seen.get(ev["trip_id"])
        if ids is None:
            results.append("unknown_trip")
        elif ev["event_id"] in ids:
            results.append("duplicate")
        else:
            ids.add(ev["event_id"])
            results.append("applied")
            ops.append(UpdateOne({"_id": ev["trip_id"], "recent_event_ids": {"$ne": ev["event_id"]}},
                                 update_for(ev)))
    if ops:
        r = coll.bulk_write(ops, ordered=True)
        if r.matched_count != len(ops):
            log.warning("matched %d of %d: concurrent writer?", r.matched_count, len(ops))
            miss = len(ops) - r.matched_count
            for i in range(len(results) - 1, -1, -1):   # точно, які саме, не знаємо: позначаємо останні
                if miss and results[i] == "applied":
                    results[i], miss = "duplicate", miss - 1
    return results


# --------------------------------------------------------------------- кеш Search API
class Caches:
    """DEL ключів наявності в усіх Redis; недоступний Redis пропускаємо 5 с."""

    def __init__(self, addrs: str):
        self.items = []
        for a in filter(None, (x.strip() for x in addrs.split(","))):
            host, _, port = a.rpartition(":")
            self.items.append([a, redis.Redis(host=host, port=int(port), socket_timeout=0.3,
                                              socket_connect_timeout=0.3), 0.0])

    def invalidate(self, trip_ids) -> None:
        keys = [f"{CACHE_PREFIX}{t}" for t in trip_ids]
        if not keys:
            return
        for item in self.items:
            if item[2] > time.monotonic():
                continue
            try:
                item[1].delete(*keys)
            except redis.RedisError as e:
                log.warning("redis %s: %s", item[0], e)
                m.errors_total.labels(DC, "redis").inc()
                item[2] = time.monotonic() + 5


# --------------------------------------------------------------------- цикл
def mongo_uri() -> str:
    members = os.environ.get("MONGO_RS_MEMBERS", "127.0.0.1:17017")
    topo = "directConnection=true" if os.environ.get("MONGO_DIRECT", "0") == "1" else "replicaSet=rs0"
    return f"mongodb://{members}/?{topo}"


def make_consumer(on_assign, on_revoke) -> Consumer:
    c = Consumer({
        "bootstrap.servers": os.environ.get("KAFKA_ADDR", "localhost:19092"),
        "group.id": GROUP,
        "client.id": f"projector-{DC}",
        "enable.auto.commit": False,
        "auto.offset.reset": "earliest",
    })
    c.subscribe([TOPIC], on_assign=on_assign, on_revoke=on_revoke)
    return c


def header(msg, name: str) -> str:
    for k, v in msg.headers() or []:
        if k == name:
            return v.decode() if v else ""
    return ""


def report_lag(consumer: Consumer, parts: set[int]) -> None:
    for p in sorted(parts):
        tp = TopicPartition(TOPIC, p)
        lo, hi = consumer.get_watermark_offsets(tp, timeout=1)
        pos = consumer.position([tp])[0].offset
        if pos < 0:
            pos = consumer.committed([tp], timeout=1)[0].offset
        m.consumer_lag.labels(DC, str(p)).set(max(0, hi - (pos if pos >= 0 else lo)))


def run(state: dict, stop: threading.Event) -> None:
    client = MongoClient(mongo_uri(), tz_aware=True, serverSelectionTimeoutMS=5000)
    coll = client.get_database(MONGO_DB, write_concern=WriteConcern("majority", wtimeout=10000)).availability
    caches = Caches(os.environ.get("REDIS_ADDR", ""))
    parts: set[int] = set()

    def on_assign(_c, tps):
        parts.update(tp.partition for tp in tps)

    def on_revoke(_c, tps):
        for tp in tps:
            parts.discard(tp.partition)
            try:
                m.consumer_lag.remove(DC, str(tp.partition))
            except KeyError:
                pass

    consumer = make_consumer(on_assign, on_revoke)
    last_lag = 0.0
    while not stop.is_set():
        try:
            # consume(n, timeout) чекає, доки набереться n або мине timeout: при малому потоці це +0.5 с
            # лагу на кожну пачку. Тому чекаємо лише перше повідомлення, решту беремо з буфера без очікування.
            msgs = consumer.consume(num_messages=1, timeout=0.5)
            if msgs:
                msgs += consumer.consume(num_messages=BATCH - 1, timeout=0)
        except KafkaException as e:
            log.warning("consume: %s", e)
            m.errors_total.labels(DC, "kafka").inc()
            stop.wait(1)
            continue
        events = []
        for msg in msgs:
            if msg.error():
                if msg.error().code() != KafkaError._PARTITION_EOF:
                    log.warning("message error: %s", msg.error())
                    m.errors_total.labels(DC, "kafka").inc()
                continue
            try:
                events.append(decode(msg.value(), header(msg, "content-type")))
            except (ValueError, KeyError) as e:     # отруйне повідомлення: пропускаємо, щоб не стати
                log.error("decode offset %s/%s: %s", msg.partition(), msg.offset(), e)
                m.errors_total.labels(DC, "decode").inc()
        if events:
            t0 = time.perf_counter()
            while not stop.is_set():
                try:
                    results = apply_batch(coll, events)
                    break
                except PyMongoError as e:       # наприклад вибори primary: повторюємо ту саму пачку
                    log.warning("mongo: %s: %s", type(e).__name__, e)
                    m.errors_total.labels(DC, "mongo").inc()
                    stop.wait(1)
            else:
                break
            now = time.time()
            for ev, res in zip(events, results):
                m.applied_total.labels(DC, ev["type"], res).inc()
                if res == "applied":
                    m.lag_seconds.labels(DC).observe(max(0.0, now - ev["occurred_at_ms"] / 1000))
            caches.invalidate({ev["trip_id"] for ev, res in zip(events, results) if res == "applied"})
            m.batch_seconds.labels(DC).observe(time.perf_counter() - t0)
        if msgs:
            try:
                consumer.commit(asynchronous=False)
            except KafkaException as e:     # напр. rebalance: повідомлення прийдуть знову, фільтр їх відкине
                if e.args[0].code() != KafkaError._NO_OFFSET:
                    log.warning("commit: %s", e)
                    m.errors_total.labels(DC, "kafka").inc()
        if time.monotonic() - last_lag >= LAG_EVERY_S:
            try:
                report_lag(consumer, parts)
            except KafkaException as e:
                log.warning("lag: %s", e)
            last_lag = time.monotonic()
        state["last_ok"] = time.time()
    consumer.close()
    client.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO)
    app.state.status = {"last_ok": None}
    stop = threading.Event()
    worker = asyncio.get_running_loop().run_in_executor(None, run, app.state.status, stop)
    yield
    stop.set()
    await worker


app = FastAPI(title="UZ Availability Projector", lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "dc": DC, "last_ok": app.state.status["last_ok"]}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
