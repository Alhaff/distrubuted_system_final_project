"""Search API (Р3): пошук рейсів, рейс зі складом, схема вагона.

Контракт: contracts/openapi.yaml (tag search), документи: contracts/mongo.md.
Каталог (trips, wagon_layouts) і наявність (availability) читаються з MongoDB з readPreference=nearest.
Наявність рейсу кешується в Redis на SEARCH_CACHE_TTL_S (ключ на рейс), каталог не кешується.
Стан місць схеми вагона: availability.seats (лише не FREE місця), as_of = availability.updated_at.

Змінні оточення:
    DC_NAME
    MONGO_RS_MEMBERS   host:port,... членів rs0, за замовчуванням 127.0.0.1:17017
    MONGO_DB           база, uz
    MONGO_DIRECT       1 = directConnection до одного члена (з хоста, тести), 0 = replicaSet=rs0
    REDIS_ADDR         HOST:PORT Redis, за замовчуванням 127.0.0.1:16379
    SEARCH_CACHE_TTL_S TTL кешу наявності, 1
"""
import json
import os
import time
from contextlib import asynccontextmanager
from datetime import date as Date, datetime
from typing import Literal

import redis.asyncio as aioredis
from fastapi import FastAPI, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from . import metrics as m

DC = m.DC
SERVICE = m.SERVICE


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


MONGO_DB = env("MONGO_DB", "uz")
CACHE_TTL_MS = int(float(env("SEARCH_CACHE_TTL_S", "1")) * 1000)
CACHE_PREFIX = f"search:{MONGO_DB}:avail:"


def mongo_uri() -> str:
    members = env("MONGO_RS_MEMBERS", "127.0.0.1:17017")
    topo = "directConnection=true" if env("MONGO_DIRECT", "0") == "1" else "replicaSet=rs0"
    return f"mongodb://{members}/?{topo}&readPreference=nearest"


@asynccontextmanager
async def lifespan(app: FastAPI):
    mongo = AsyncMongoClient(mongo_uri(), tz_aware=True, serverSelectionTimeoutMS=3000)
    host, _, port = env("REDIS_ADDR", "127.0.0.1:16379").rpartition(":")
    app.state.db = mongo[MONGO_DB]
    app.state.redis = aioredis.Redis(host=host, port=int(port), socket_timeout=0.5,
                                     socket_connect_timeout=0.5)
    app.state.layouts = {}
    try:
        yield
    finally:
        await app.state.redis.aclose()
        await mongo.close()


app = FastAPI(title="UZ Search API", lifespan=lifespan)


# --------------------------------------------------------------------- спільне
def err(status: int, code: str, message: str, **extra) -> JSONResponse:
    return JSONResponse({"code": code, "message": message, **extra}, status_code=status)


@app.middleware("http")
async def observe(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if route not in ("/metrics", "/healthz"):
        m.http_requests_total.labels(DC, SERVICE, route, request.method, str(response.status_code)).inc()
        m.http_request_seconds.labels(DC, SERVICE, route, request.method).observe(time.perf_counter() - t0)
        size = request.headers.get("content-length")
        if size:
            fmt = "proto" if "protobuf" in request.headers.get("content-type", "") else "json"
            m.http_request_bytes.labels(DC, SERVICE, route, fmt).observe(int(size))
    return response


@app.exception_handler(RequestValidationError)
async def on_validation(_: Request, exc: RequestValidationError):
    return err(400, "VALIDATION_ERROR", str(exc.errors()[:3]))


@app.exception_handler(PyMongoError)
async def on_mongo_down(_: Request, exc: PyMongoError):
    # у ErrorResponse немає окремого коду для сховища читання, беремо найближчий
    return err(503, "SHARD_UNAVAILABLE", f"mongo unavailable: {type(exc).__name__}", retry_after_s=2)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "dc": DC}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


class timed:
    """search_mongo_seconds{op} навколо одного звернення до Mongo."""

    def __init__(self, op: str):
        self.h = m.mongo_seconds.labels(DC, op)

    def __enter__(self):
        self.t0 = time.perf_counter()

    def __exit__(self, *exc):
        self.h.observe(time.perf_counter() - self.t0)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


# --------------------------------------------------------------------- наявність
async def availability(trip_ids: list[int], op: str) -> dict[int, dict]:
    """Документи availability (без recent_event_ids): спершу Redis, решта з Mongo і в кеш."""
    if not trip_ids:
        return {}
    r = app.state.redis
    out: dict[int, dict] = {}
    try:
        cached = await r.mget([f"{CACHE_PREFIX}{t}" for t in trip_ids])
    except RedisError:
        cached = [None] * len(trip_ids)
    missing = []
    for t, raw in zip(trip_ids, cached):
        if raw is None:
            missing.append(t)
        else:
            out[t] = json.loads(raw)
    if len(out):
        m.cache_total.labels(DC, "hit").inc(len(out))
    if not missing:
        return out
    m.cache_total.labels(DC, "miss").inc(len(missing))
    with timed(op):
        docs = await app.state.db.availability.find(
            {"_id": {"$in": missing}}, {"recent_event_ids": 0}).to_list(None)
    fresh = {}
    for d in docs:
        d["updated_at"] = iso(d.get("updated_at"))
        tid = d.pop("_id")
        out[tid] = fresh[tid] = d
    if fresh:
        try:
            async with r.pipeline(transaction=False) as p:
                for tid, d in fresh.items():
                    p.set(f"{CACHE_PREFIX}{tid}", json.dumps(d, ensure_ascii=False), px=CACHE_TTL_MS)
                await p.execute()
        except RedisError:
            pass
    return out


async def layout(layout_id: str) -> dict | None:
    """wagon_layouts статичні (пише лише seed), тримаємо в пам'яті процесу."""
    lay = app.state.layouts.get(layout_id)
    if lay is None:
        with timed("seats"):
            lay = await app.state.db.wagon_layouts.find_one({"_id": layout_id})
        if lay is not None:
            app.state.layouts[layout_id] = lay
    return lay


def summary(trip: dict, avail: dict | None) -> dict:
    return {
        "trip_id": trip["_id"], "train_no": trip["train_no"], "from": trip["from"], "to": trip["to"],
        "departure": iso(trip["departure"]), "arrival": iso(trip["arrival"]),
        "free_by_class": (avail or {}).get("by_class", {}),
    }


SUMMARY_FIELDS = {"train_no": 1, "from": 1, "to": 1, "departure": 1, "arrival": 1}


# --------------------------------------------------------------------- маршрути
@app.get("/api/search")
async def search(
    from_: str = Query(alias="from", min_length=1, max_length=32),
    to: str = Query(min_length=1, max_length=32),
    date: Date = Query(),
    seat_class: Literal["П", "К", "СВ"] | None = Query(default=None),
):
    with timed("search"):
        trips = await app.state.db.trips.find(
            {"from": from_.upper(), "to": to.upper(), "date": date.isoformat()},
            SUMMARY_FIELDS).sort("departure", 1).to_list(None)
    avail = await availability([t["_id"] for t in trips], "search")
    out = [summary(t, avail.get(t["_id"])) for t in trips]
    if seat_class:
        out = [t for t in out if t["free_by_class"].get(seat_class, 0) > 0]
    return {"trips": out}


@app.get("/api/trips/{trip_id}")
async def trip_details(trip_id: int):
    with timed("trip"):
        trip = await app.state.db.trips.find_one({"_id": trip_id}, {**SUMMARY_FIELDS, "wagons": 1})
    if trip is None:
        return err(404, "NOT_FOUND", f"trip {trip_id} not found")
    avail = (await availability([trip_id], "trip")).get(trip_id)
    by_wagon = (avail or {}).get("by_wagon", {})
    return {**summary(trip, avail),
            "wagons": [{"no": w["no"], "type": w["type"], "layout_id": w["layout_id"],
                        "free": by_wagon.get(str(w["no"]), 0)} for w in trip["wagons"]]}


@app.get("/api/trips/{trip_id}/wagons/{wagon_no}/seats")
async def wagon_seats(trip_id: int, wagon_no: int = Path(ge=1, le=31)):
    with timed("seats"):
        trip = await app.state.db.trips.find_one(
            {"_id": trip_id}, {"wagons": {"$elemMatch": {"no": wagon_no}}})
    if trip is None or not trip.get("wagons"):
        return err(404, "NOT_FOUND", f"trip {trip_id} wagon {wagon_no} not found")
    wagon = trip["wagons"][0]
    lay = await layout(wagon["layout_id"])
    if lay is None:
        return err(404, "NOT_FOUND", f"layout {wagon['layout_id']} not found")
    avail = (await availability([trip_id], "seats")).get(trip_id) or {}
    states = avail.get("seats", {}).get(str(wagon_no), {})
    return {
        "trip_id": trip_id, "wagon_no": wagon_no, "type": wagon["type"],
        "as_of": avail.get("updated_at"),
        "seats": [{"no": s["no"], "berth": s["berth"], "compartment": s["compartment"],
                   "price_uah": wagon["price_uah"], "status": states.get(str(s["no"]), "FREE")}
                  for s in lay["seats"]],
    }
