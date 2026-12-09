"""Booking API (Р2): hold, оплата з confirm, скасування hold, стан замовлення.

Контракт: contracts/openapi.yaml (tag booking). SQL-функції: db/booking_functions.sql.
Формат: JSON за замовчуванням, application/x-protobuf (common/booking_pb2.py з contracts/booking.proto)
для тіла hold і pay за Content-Type; відповідь і ErrorResponse у Protobuf, якщо Accept містить
application/x-protobuf. Токен допуску перевіряє nginx (auth_request до Admission), сюди він не доходить.

Змінні оточення:
    DC_NAME        мітка dc у метриках і подіях
    PG_ADDR        HOST:PORT PostgreSQL (у S7 coordinator Citus), за замовчуванням localhost:15432
    PG_USER, PG_PASSWORD, PG_DB
    POOL_MIN, POOL_MAX, POOL_MAX_LIFETIME_S (600; без prepared statements, див. lifespan)
    HOLD_TTL_S     TTL hold, 600
    PAYMENT_STUB   1 = оплата завжди успішна без Payment Mock
    PAYMENT_ADDR   HOST:PORT Payment Mock (коли PAYMENT_STUB=0)
    PG_SYNC        on / off, лише мітка sync для booking_confirm_seconds (E5)
    INVENTORY_KEY  trip_id (book_hold) / trip_wagon (book_hold_tw на seat_inventory_tw, E4). trip_wagon
                   змінює лише hold: оплата, скасування і стан замовлення працюють з таблицями trip_id,
                   тому для hold з trip_wagon вони дають 404 (E4 міряє лише hold)
    INVENTORY_BACKEND pg / mongo (E3): де робиться hold, app/inventory.py (InventoryRepository). mongo: лише hold
                   у wagon_inventory, решта ендпоінтів працює з PG і для такого hold дає 404
    MONGO_RS_MEMBERS, MONGO_DB, MONGO_DIRECT  лише для INVENTORY_BACKEND=mongo
"""
import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import psycopg
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from google.protobuf.message import DecodeError
from pydantic import BaseModel, Field, ValidationError, field_validator

from common import booking_pb2 as pb
from pymongo.errors import PyMongoError

from . import metrics as m
from .inventory import HoldArgs, make_inventory

DC = m.DC
SERVICE = m.SERVICE


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def conninfo() -> str:
    # E7: PG_ADDR першим, далі PG_FALLBACK_ADDRS. libpq бере перший вузол, що приймає запис: після failover
    # і rejoin вузол свого DC може стати standby, тоді нові з'єднання йдуть на coordinator.
    addrs = [env("PG_ADDR", "localhost:15432")] + [a for a in env("PG_FALLBACK_ADDRS", "").split(",") if a]
    hp = [a.rpartition(":") for a in addrs]
    return psycopg.conninfo.make_conninfo(
        host=",".join(h for h, _, _ in hp), port=",".join(p for _, _, p in hp),
        target_session_attrs="read-write", connect_timeout=3,
        user=env("PG_USER", "uz"), password=env("PG_PASSWORD", "uz"),
        dbname=env("PG_DB", "uz"), options=f"-c uz.dc={DC}", application_name=f"booking-{DC}")


HOLD_TTL = timedelta(seconds=int(env("HOLD_TTL_S", "600")))
PAYMENT_STUB = env("PAYMENT_STUB", "1") == "1"
PAYMENT_ADDR = env("PAYMENT_ADDR", "localhost:18040")
PG_SYNC = env("PG_SYNC", "on")
PAYMENT_TIMEOUT_S = float(env("PAYMENT_TIMEOUT_S", "2"))
PAYMENT_ATTEMPTS = int(env("PAYMENT_ATTEMPTS", "3"))
INVENTORY_KEY = env("INVENTORY_KEY", "trip_id")
if INVENTORY_KEY not in ("trip_id", "trip_wagon"):
    raise SystemExit(f"INVENTORY_KEY={INVENTORY_KEY}: очікується trip_id або trip_wagon")


# --------------------------------------------------------------------- моделі
class HoldRequest(BaseModel):
    trip_id: int
    wagon_no: int = Field(ge=1, le=31)
    seats: list[int] = Field(min_length=1, max_length=4)
    user_id: int

    @field_validator("seats")
    @classmethod
    def unique(cls, v: list[int]) -> list[int]:
        if len(set(v)) != len(v):
            raise ValueError("seats must be unique")
        return v


class Passenger(BaseModel):
    seat_no: int
    name: str = Field(min_length=1)


class PayRequest(BaseModel):
    trip_id: int
    order_id: uuid.UUID
    passengers: list[Passenger] = Field(min_length=1, max_length=4)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra):
        self.status, self.code, self.message, self.extra = status, code, message, extra


PROTO = "application/x-protobuf"


def wants_proto(request: Request | None) -> bool:
    return request is not None and PROTO in request.headers.get("accept", "")


def err(status: int, code: str, message: str, request: Request | None = None, **extra) -> Response:
    headers = {}
    if "retry_after_s" in extra:
        headers["Retry-After"] = str(extra["retry_after_s"])
    if wants_proto(request):
        body = pb.ErrorResponse(code=code, message=message, retry_after_s=extra.get("retry_after_s", 0),
                                unavailable_seats=extra.get("unavailable_seats", []))
        return Response(body.SerializeToString(), status_code=status, headers=headers, media_type=PROTO)
    return JSONResponse({"code": code, "message": message, **extra}, status_code=status, headers=headers)


# --------------------------------------------------------------------- кодування
# Proto -> dict з тими самими іменами полів, що в JSON; далі однакова валідація pydantic.
def hold_req_dict(msg: pb.HoldRequest) -> dict:
    return {"trip_id": msg.trip_id, "wagon_no": msg.wagon_no, "seats": list(msg.seats), "user_id": msg.user_id}


def pay_req_dict(msg: pb.PayRequest) -> dict:
    return {"trip_id": msg.trip_id, "order_id": msg.order_id,
            "passengers": [{"seat_no": p.seat_no, "name": p.name} for p in msg.passengers]}


def hold_resp_pb(d: dict) -> pb.HoldResponse:
    return pb.HoldResponse(**d)


def pay_resp_pb(d: dict) -> pb.PayResponse:
    return pb.PayResponse(
        order_id=d["order_id"], status=pb.OrderStatus.Value(d["status"]),
        tickets=[pb.Ticket(**{k: t[k] for k in ("ticket_id", "wagon_no", "seat_no", "passenger_name", "price_kop")})
                 for t in d["tickets"]])


async def parse_body(request: Request, model, pb_cls, to_dict):
    raw = await request.body()
    try:
        if request.headers.get("content-type", "").startswith(PROTO):
            data = to_dict(pb_cls.FromString(raw))
        else:
            data = json.loads(raw)
        return model.model_validate(data)
    except (DecodeError, ValueError) as e:   # ValidationError теж ValueError
        msg = str(e.errors()[:3]) if isinstance(e, ValidationError) else f"bad body: {type(e).__name__}"
        raise ApiError(400, "VALIDATION_ERROR", msg)


def respond(request: Request, payload: dict, status: int, to_pb) -> Response:
    if wants_proto(request):
        return Response(to_pb(payload).SerializeToString(), status_code=status, media_type=PROTO)
    return JSONResponse(payload, status_code=status)


def ms(ts: datetime) -> int:
    return int(ts.timestamp() * 1000)


def kop(uah: Decimal) -> int:
    return int((Decimal(uah) * 100).to_integral_value())


def ticket_json(t: dict) -> dict:
    return {"ticket_id": str(t["ticket_id"]), "wagon_no": t["wagon_no"], "seat_no": t["seat_no"],
            "passenger_name": t["passenger_name"], "price_kop": kop(t["price_uah"]),
            "status": str(t["status"])}


# --------------------------------------------------------------------- застосунок
@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = AsyncConnectionPool(
        conninfo(), min_size=int(env("POOL_MIN", "2")), max_size=int(env("POOL_MAX", "20")),
        # prepare_threshold None: без серверних prepared statements. На worker Citus (MX) кожен підготовлений
        # запит кешує плани по кожному локальному шарду, і довгоживуче з'єднання росло до 350 МБ: 20 з'єднань
        # пулу вичерпали 8 ГБ VM dc-b (E6, 2026-12-08). max_lifetime: з'єднання не живуть вічно в будь-якому разі.
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None},
        max_lifetime=float(env("POOL_MAX_LIFETIME_S", "600")), open=False,
        # check: перед видачею з'єднання з пулу короткий запит. Після failover або rejoin вузол PG
        # перезапускається, і всі з'єднання пулу мертві: без перевірки кожне давало 503 AdminShutdown
        # по одному разу (до 20 запитів поспіль, демо з відрізанням DC 2026-12-09). Ціна: один round trip
        # до вузла, з яким з'єднаний Booking API (свій DC).
        check=AsyncConnectionPool.check_connection)
    await pool.open()
    app.state.pool = pool
    app.state.http = httpx.AsyncClient(timeout=PAYMENT_TIMEOUT_S)

    def in_use() -> float:
        s = pool.get_stats()
        return s.get("pool_size", 0) - s.get("pool_available", 0)

    m.db_pool_in_use.labels(DC).set_function(in_use)
    # читається тут, а не при імпорті: тести перемикають бекенд через env
    app.state.inventory = make_inventory(env("INVENTORY_BACKEND", "pg"), pool, INVENTORY_KEY)
    try:
        yield
    finally:
        await app.state.inventory.close()
        await app.state.http.aclose()
        await pool.close()


app = FastAPI(title="UZ Booking API", lifespan=lifespan)
def clock() -> datetime:   # $now для SQL; тести підміняють main.clock
    return datetime.now(timezone.utc)


def now() -> datetime:
    return clock()


@app.middleware("http")
async def observe(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if route not in ("/metrics", "/healthz"):
        dt = time.perf_counter() - t0
        m.http_requests_total.labels(DC, SERVICE, route, request.method, str(response.status_code)).inc()
        m.http_request_seconds.labels(DC, SERVICE, route, request.method).observe(dt)
        size = request.headers.get("content-length")
        if size:
            fmt = "proto" if "protobuf" in request.headers.get("content-type", "") else "json"
            m.http_request_bytes.labels(DC, SERVICE, route, fmt).observe(int(size))
    return response


@app.exception_handler(RequestValidationError)
async def on_validation(request: Request, exc: RequestValidationError):
    return err(400, "VALIDATION_ERROR", str(exc.errors()[:3]), request)


@app.exception_handler(ApiError)
async def on_api_error(request: Request, exc: ApiError):
    return err(exc.status, exc.code, exc.message, request, **exc.extra)


@app.exception_handler(psycopg.OperationalError)
async def on_db_down(request: Request, exc: psycopg.OperationalError):
    return err(503, "SHARD_UNAVAILABLE", f"database unavailable: {type(exc).__name__}", request,
               retry_after_s=2)


@app.exception_handler(psycopg.errors.ReadOnlySqlTransaction)
async def on_read_only(request: Request, exc: psycopg.errors.ReadOnlySqlTransaction):
    # E7: вузол став standby. Помилка тимчасова, як і недоступність бази, тому 503, а не 500
    return err(503, "SHARD_UNAVAILABLE", "database node is read-only (failover in progress)", request,
               retry_after_s=2)


@app.exception_handler(PyMongoError)
async def on_mongo_down(request: Request, exc: PyMongoError):
    return err(503, "SHARD_UNAVAILABLE", f"inventory unavailable: {type(exc).__name__}", request,
               retry_after_s=2)


@app.exception_handler(TimeoutError)
async def on_pool_timeout(request: Request, exc: TimeoutError):
    return err(503, "SHARD_UNAVAILABLE", "database pool timeout", request, retry_after_s=2)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "dc": DC}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def need_key(key: str | None) -> str:
    if not key or len(key) > 64:
        raise ApiError(400, "VALIDATION_ERROR", "Idempotency-Key header required (<= 64 chars)")
    return key


# --------------------------------------------------------------------- hold
@app.post("/api/booking/trips/{trip_id}/holds", status_code=201)
async def create_hold(request: Request, trip_id: int,
                      idempotency_key: str | None = Header(default=None)):
    key = need_key(idempotency_key)
    body = await parse_body(request, HoldRequest, pb.HoldRequest, hold_req_dict)
    if body.trip_id != trip_id:
        raise ApiError(400, "VALIDATION_ERROR", "trip_id in body does not match path")
    t0 = time.perf_counter()
    result = "error"
    try:
        res = await app.state.inventory.hold(HoldArgs(trip_id, body.wagon_no, body.seats, body.user_id, key,
                                                      now(), HOLD_TTL))
        result = res.result.lower()
        if result == "seat_taken":
            raise ApiError(409, "SEAT_TAKEN", "some seats are not available", unavailable_seats=res.seats)
        if result == "key_reused":
            result = "error"
            raise ApiError(422, "IDEMPOTENCY_KEY_REUSED", "key already used with another body")
        payload = {
            "hold_id": str(res.hold_id), "order_id": str(res.order_id), "trip_id": trip_id,
            "wagon_no": body.wagon_no, "seats": res.seats,
            "expires_at_ms": ms(res.expires_at), "amount_kop": kop(res.amount_uah),
            "replayed": result == "replay",
        }
        return respond(request, payload, 200 if result == "replay" else 201, hold_resp_pb)
    except (psycopg.OperationalError, TimeoutError, PyMongoError):
        result = "shard_unavailable"
        raise
    finally:
        m.hold_total.labels(DC, result).inc()
        m.hold_seconds.labels(DC, result).observe(time.perf_counter() - t0)


@app.delete("/api/booking/trips/{trip_id}/holds/{hold_id}", status_code=204)
async def cancel_hold(trip_id: int, hold_id: uuid.UUID):
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT * FROM book_release(%s, %s, 'CANCELLED', 'EXPIRED', 'RELEASE_CANCELLED', %s)",
            (trip_id, hold_id, now()))).fetchone()
    if row["result"] == "NOT_FOUND":
        raise ApiError(404, "NOT_FOUND", "hold not found")
    if row["result"] == "NOT_ACTIVE":
        raise ApiError(410, "HOLD_EXPIRED", "hold is no longer active")
    return Response(status_code=204)


# --------------------------------------------------------------------- order
async def load_order(conn, trip_id: int, order_id: uuid.UUID) -> dict:
    row = await (await conn.execute(
        """SELECT o.order_id, o.hold_id, o.status, o.amount_uah, h.wagon_no, h.seats,
                  h.expires_at, h.status AS hold_status
             FROM orders o JOIN holds h ON h.trip_id = o.trip_id AND h.hold_id = o.hold_id
            WHERE o.trip_id = %s AND o.order_id = %s""", (trip_id, order_id))).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "order not found")
    return row


async def load_tickets(conn, trip_id: int, order_id: uuid.UUID) -> list[dict]:
    rows = await (await conn.execute(
        """SELECT ticket_id, wagon_no, seat_no, passenger_name, price_uah, status
             FROM tickets WHERE trip_id = %s AND order_id = %s ORDER BY seat_no""",
        (trip_id, order_id))).fetchall()
    return [ticket_json(t) for t in rows]


@app.get("/api/booking/trips/{trip_id}/orders/{order_id}")
async def get_order(trip_id: int, order_id: uuid.UUID):
    async with app.state.pool.connection() as conn:
        o = await load_order(conn, trip_id, order_id)
        tickets = await load_tickets(conn, trip_id, order_id)
    return {"order_id": str(o["order_id"]), "trip_id": trip_id, "hold_id": str(o["hold_id"]),
            "status": str(o["status"]), "amount_kop": kop(o["amount_uah"]),
            "expires_at_ms": ms(o["expires_at"]), "tickets": tickets}


# --------------------------------------------------------------------- pay
async def charge(payment_id: uuid.UUID, order_id: uuid.UUID, key: str, amount_kop: int) -> tuple[str, str]:
    """Повертає (status, provider_ref). Ретраї з тим самим Idempotency-Key."""
    if PAYMENT_STUB:
        return "SUCCEEDED", f"stub-{payment_id}"
    last: Exception | None = None
    for attempt in range(PAYMENT_ATTEMPTS):
        if attempt:
            m.payment_retries_total.labels(DC).inc()
        try:
            r = await app.state.http.post(
                f"http://{PAYMENT_ADDR}/payments", headers={"Idempotency-Key": key},
                json={"order_id": str(order_id), "amount_kop": amount_kop})
            r.raise_for_status()
            j = r.json()
            return j["status"], j.get("provider_ref", "")
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as e:
            last = e
            await asyncio.sleep(0.05 * (attempt + 1))
    raise ApiError(503, "SHARD_UNAVAILABLE", f"payment provider unavailable: {type(last).__name__}",
                   retry_after_s=2)


async def refund(provider_ref: str) -> None:
    """Компенсація. У Payment Mock (contracts) немає refund, тож лише стан REFUNDED у БД."""
    return None


@app.post("/api/booking/trips/{trip_id}/orders/{order_id}/pay")
async def pay(request: Request, trip_id: int, order_id: uuid.UUID,
              idempotency_key: str | None = Header(default=None)):
    key = need_key(idempotency_key)
    body = await parse_body(request, PayRequest, pb.PayRequest, pay_req_dict)
    if body.trip_id != trip_id or body.order_id != order_id:
        raise ApiError(400, "VALIDATION_ERROR", "trip_id / order_id in body do not match path")
    t0 = time.perf_counter()
    result = "error"
    try:
        result, resp = await _pay(trip_id, order_id, body, key)
        return respond(request, resp, 200, pay_resp_pb)
    except ApiError as e:
        result = {402: "payment_failed", 410: "hold_expired"}.get(e.status, "error")
        if e.extra.pop("_late", False):
            result = "refunded_late"
        raise
    finally:
        m.pay_total.labels(DC, result).inc()
        m.pay_seconds.labels(DC).observe(time.perf_counter() - t0)


async def _pay(trip_id: int, order_id: uuid.UUID, body: PayRequest, key: str):
    pool = app.state.pool
    t_now = now()

    # 1. Стан замовлення і реєстрація платежу (одна транзакція, рядок orders під FOR UPDATE)
    async with pool.connection() as conn:
        async with conn.transaction():
            o = await load_order(conn, trip_id, order_id)
            await conn.execute("SELECT 1 FROM orders WHERE trip_id = %s AND order_id = %s FOR UPDATE",
                               (trip_id, order_id))
            status = str(o["status"])
            if status == "TICKETED":
                return "ticketed", {"order_id": str(order_id), "status": status,
                                    "tickets": await load_tickets(conn, trip_id, order_id)}
            if status == "PAYMENT_FAILED":
                raise ApiError(402, "PAYMENT_FAILED", "payment failed earlier, seats released")
            if status in ("EXPIRED", "REFUNDED") or str(o["hold_status"]) != "ACTIVE":
                raise ApiError(410, "HOLD_EXPIRED", f"order is {status}")

            seats = sorted(o["seats"])
            if sorted(p.seat_no for p in body.passengers) != seats:
                raise ApiError(400, "VALIDATION_ERROR", f"passengers must cover seats {seats}")

            pays = await (await conn.execute(
                """SELECT payment_id, order_id, idempotency_key, status FROM payments
                    WHERE trip_id = %s AND (idempotency_key = %s OR order_id = %s)""",
                (trip_id, key, order_id))).fetchall()
            if any(p["idempotency_key"] == key and p["order_id"] != order_id for p in pays):
                raise ApiError(422, "IDEMPOTENCY_KEY_REUSED", "key already used for another order")
            mine = next((p for p in pays if p["order_id"] == order_id), None)

            if mine is None:
                if o["expires_at"] < t_now:
                    expired = True     # ще не платили, hold минув: не списуємо гроші
                else:
                    expired = False
                    mine = {"payment_id": uuid.uuid4(), "idempotency_key": key}
                    await conn.execute(
                        """INSERT INTO payments (trip_id, payment_id, order_id, idempotency_key, amount_uah,
                                                 status, attempts, created_at, updated_at)
                           VALUES (%s, %s, %s, %s, %s, 'PENDING', 1, %s, %s)""",
                        (trip_id, mine["payment_id"], order_id, key, o["amount_uah"], t_now, t_now))
                    await conn.execute(
                        """UPDATE orders SET status = 'PAYMENT_PENDING', updated_at = %s
                            WHERE trip_id = %s AND order_id = %s AND status = 'CREATED'""",
                        (t_now, trip_id, order_id))
            else:
                expired = False
                # повтор (той самий або інший ключ): до провайдера йдемо з ключем першого платежу
                await conn.execute(
                    "UPDATE payments SET attempts = attempts + 1, updated_at = %s "
                    "WHERE trip_id = %s AND payment_id = %s", (t_now, trip_id, mine["payment_id"]))

        if expired:
            await conn.execute(
                "SELECT * FROM book_release(%s, %s, 'EXPIRED', 'EXPIRED', 'RELEASE_EXPIRED', %s)",
                (trip_id, o["hold_id"], t_now))
            raise ApiError(410, "HOLD_EXPIRED", "hold expired before payment")

    # 2. Оплата поза транзакцією
    p_status, provider_ref = await charge(mine["payment_id"], order_id, mine["idempotency_key"],
                                          kop(o["amount_uah"]))
    t_now = now()

    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE payments SET provider_ref = %s, updated_at = %s WHERE trip_id = %s AND payment_id = %s",
            (provider_ref, t_now, trip_id, mine["payment_id"]))

        if p_status != "SUCCEEDED":
            await conn.execute(
                "UPDATE payments SET status = 'FAILED' WHERE trip_id = %s AND payment_id = %s",
                (trip_id, mine["payment_id"]))
            await conn.execute(
                "SELECT * FROM book_release(%s, %s, 'CANCELLED', 'PAYMENT_FAILED', 'RELEASE_PAYMENT_FAILED', %s)",
                (trip_id, o["hold_id"], t_now))
            raise ApiError(402, "PAYMENT_FAILED", "payment declined, seats released")

        # 3. Confirm: перевірка hold_id на кожному місці, одна транзакція
        tc = time.perf_counter()
        rows = await (await conn.execute(
            "SELECT * FROM book_confirm(%s, %s, %s, %s, %s)",
            (trip_id, order_id, mine["payment_id"],
             Jsonb([p.model_dump() for p in body.passengers]), t_now))).fetchall()
        m.confirm_seconds.labels(DC, PG_SYNC).observe(time.perf_counter() - tc)

    res = rows[0]["result"]
    if res in ("OK", "ALREADY"):
        return "ticketed", {"order_id": str(order_id), "status": "TICKETED",
                            "tickets": [ticket_json(t) for t in rows]}
    if res == "HOLD_LOST":
        await refund(provider_ref)
        raise ApiError(410, "HOLD_EXPIRED", "hold lost before confirm, payment refunded", _late=True)
    raise ApiError(410, "HOLD_EXPIRED", "order is not payable")


# --------------------------------------------------------------------- refund
@app.post("/api/booking/trips/{trip_id}/tickets/{ticket_id}/refund")
async def refund_ticket(trip_id: int, ticket_id: uuid.UUID,
                        idempotency_key: str | None = Header(default=None)):
    """Повернення квитка (book_refund, один round trip). Повтор теж 200 з тим самим квитком."""
    need_key(idempotency_key)
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute("SELECT * FROM book_refund(%s, %s, %s)",
                                        (trip_id, ticket_id, now()))).fetchone()
    m.refund_total.labels(DC, row["result"].lower()).inc()
    if row["result"] == "NOT_FOUND":
        raise ApiError(404, "NOT_FOUND", "ticket not found")
    return ticket_json(row)
