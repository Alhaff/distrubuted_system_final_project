"""Admission Service (Р1): черга допуску на відкриття продажу і перевірка токена для nginx.

Контракт: contracts/openapi.yaml (tag queue, /check), метрики: contracts/observability.md.

Черга в Redis (ключі з hash tag {sale_id}):
    queue:{sale_id}           ZSET user_id -> порядковий номер (INCR queue:{sale_id}:seq, суворий FIFO
                              у порядку приходу в Redis; ms-мітка часу дає нічиї між екземплярами)
    queue:{sale_id}:admitted  скільки перших позицій допущено (float: у per-dc частка ADMIT_RATE дробова)
    queue:sales               множина sale_id для фонового циклу
    admission:leader          id екземпляра, який збільшує admitted (SET NX з TTL, продовжує лише власник)

Фоновий цикл щосекунди: лідер робить admitted = min(admitted + ADMIT_RATE, довжина черги),
тож порожня черга не накопичує запас допусків. Усі екземпляри оновлюють admission_queue_length.

Токен: "<user_id>.<exp_ms>.<sale_id base64url>.<HMAC-SHA256 base64url>", ключ ADMISSION_SECRET.
/check перевіряє лише підпис і TTL, без Redis, тому працює в будь-якому DC.

Змінні оточення (contracts/roles.md):
    DC_NAME, DCS               мітка dc; список DC (для per-dc ділимо ADMIT_RATE на їх кількість)
    QUEUE_MODE                 global (Redis REDIS_QUEUE_ADDR) | per-dc (локальний REDIS_ADDR)
    REDIS_QUEUE_ADDR, REDIS_ADDR
    ADMIT_RATE                 користувачів/с на всю систему, 100
    ADMISSION_SECRET           ключ HMAC, однаковий у всіх DC (обов'язковий)
    ADMISSION_TOKEN_TTL_S      900
"""
import asyncio
import base64
import hashlib
import hmac
import math
import os
import time
import uuid
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from . import metrics as m

DC = m.DC
SERVICE = m.SERVICE


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


QUEUE_MODE = env("QUEUE_MODE", "global")
if QUEUE_MODE not in ("global", "per-dc"):
    raise SystemExit(f"QUEUE_MODE={QUEUE_MODE}: очікується global або per-dc")
N_DCS = max(1, len([d for d in env("DCS", DC).split(",") if d]))
ADMIT_RATE = float(env("ADMIT_RATE", "100")) / (N_DCS if QUEUE_MODE == "per-dc" else 1)
TOKEN_TTL_MS = int(float(env("ADMISSION_TOKEN_TTL_S", "900")) * 1000)
SECRET = env("ADMISSION_SECRET", "").encode()
if not SECRET:
    raise SystemExit("ADMISSION_SECRET не задано (спільний ключ HMAC з .env)")
REDIS_ADDR = env("REDIS_QUEUE_ADDR" if QUEUE_MODE == "global" else "REDIS_ADDR", "127.0.0.1:16379")
LEADER_KEY = "admission:leader"
LEADER_TTL_MS = 3000
TICK_S = 1.0
INSTANCE = f"{DC}-{uuid.uuid4().hex[:8]}"

SALE_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


def clock_ms() -> int:   # тести підміняють main.clock_ms
    return int(time.time() * 1000)


# --------------------------------------------------------------------- токен
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _sign(msg: str) -> str:
    return _b64(hmac.new(SECRET, msg.encode(), hashlib.sha256).digest())


def make_token(sale_id: str, user_id: int, now_ms: int) -> tuple[str, int]:
    exp = now_ms + TOKEN_TTL_MS
    msg = f"{user_id}.{exp}.{_b64(sale_id.encode())}"
    return f"{msg}.{_sign(msg)}", exp


def verify_token(token: str | None, now_ms: int) -> str:
    """Повертає ok | missing | invalid | expired."""
    if not token:
        return "missing"
    msg, _, sig = token.rpartition(".")
    parts = msg.split(".")
    if len(parts) != 3 or not hmac.compare_digest(sig, _sign(msg)):
        return "invalid"
    try:
        exp = int(parts[1])
    except ValueError:
        return "invalid"
    return "ok" if now_ms < exp else "expired"


# --------------------------------------------------------------------- Redis
def k_queue(sale: str) -> str:
    return f"queue:{{{sale}}}"


def k_seq(sale: str) -> str:
    return f"queue:{{{sale}}}:seq"


def k_admitted(sale: str) -> str:
    return f"queue:{{{sale}}}:admitted"


K_SALES = "queue:sales"

# KEYS: queue, seq, sales, admitted; ARGV: user, sale -> {rank, admitted}
JOIN_LUA = """
if not redis.call('ZSCORE', KEYS[1], ARGV[1]) then
  redis.call('ZADD', KEYS[1], redis.call('INCR', KEYS[2]), ARGV[1])
  redis.call('SADD', KEYS[3], ARGV[2])
end
return {redis.call('ZRANK', KEYS[1], ARGV[1]), redis.call('GET', KEYS[4]) or '0'}
"""

# KEYS: queue, admitted; ARGV: rate -> {queue_len, newly_admitted}
TICK_LUA = """
local q = redis.call('ZCARD', KEYS[1])
local a = tonumber(redis.call('GET', KEYS[2]) or '0')
local n = math.max(a, math.min(a + tonumber(ARGV[1]), q))
redis.call('SET', KEYS[2], tostring(n))
return {q, math.floor(n) - math.floor(a)}
"""

# SET NX PX, а власник лише продовжує TTL
LEADER_LUA = """
local cur = redis.call('GET', KEYS[1])
if cur == ARGV[1] then redis.call('PEXPIRE', KEYS[1], ARGV[2]) return 1 end
if not cur then redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2]) return 1 end
return 0
"""


def connect() -> aioredis.Redis:
    host, _, port = REDIS_ADDR.rpartition(":")
    return aioredis.Redis(host=host, port=int(port), socket_timeout=1, socket_connect_timeout=1,
                          decode_responses=True)


async def tick(r: aioredis.Redis, rate: float = None) -> bool:
    """Один крок фонового циклу. Повертає, чи цей екземпляр лідер."""
    rate = ADMIT_RATE * TICK_S if rate is None else rate
    leader = bool(await r.eval(LEADER_LUA, 1, LEADER_KEY, INSTANCE, LEADER_TTL_MS))
    for sale in await r.smembers(K_SALES):
        if leader:
            qlen, newly = await r.eval(TICK_LUA, 2, k_queue(sale), k_admitted(sale), rate)
            if newly:
                m.admitted_total.labels(DC, sale).inc(newly)
        else:
            qlen = await r.zcard(k_queue(sale))
        m.queue_length.labels(DC, sale).set(qlen)
    return leader


async def ticker(r: aioredis.Redis) -> None:
    nxt = time.monotonic()
    while True:
        try:
            await tick(r)
        except (RedisError, OSError):
            pass   # Redis черги недоступний: черга стоїть, /check працює далі
        nxt += TICK_S
        await asyncio.sleep(max(0.0, nxt - time.monotonic()))


# --------------------------------------------------------------------- застосунок
@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.redis = connect()
    m.admit_rate.labels(DC).set(ADMIT_RATE)
    task = asyncio.create_task(ticker(app.state.redis)) if app.state.run_ticker else None
    try:
        yield
    finally:
        if task:
            task.cancel()
        await app.state.redis.aclose()


app = FastAPI(title="UZ Admission", lifespan=lifespan)
app.state.run_ticker = True   # тести вимикають і викликають tick() самі


def err(status: int, code: str, message: str, **extra) -> JSONResponse:
    headers = {"Retry-After": str(extra["retry_after_s"])} if "retry_after_s" in extra else {}
    return JSONResponse({"code": code, "message": message, **extra}, status_code=status, headers=headers)


@app.middleware("http")
async def observe(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if route not in ("/metrics", "/healthz"):
        m.http_requests_total.labels(DC, SERVICE, route, request.method, str(response.status_code)).inc()
        m.http_request_seconds.labels(DC, SERVICE, route, request.method).observe(time.perf_counter() - t0)
        size = request.headers.get("content-length")
        if size and size != "0":
            m.http_request_bytes.labels(DC, SERVICE, route, "json").observe(int(size))
    return response


@app.exception_handler(RequestValidationError)
async def on_validation(_: Request, exc: RequestValidationError):
    return err(400, "VALIDATION_ERROR", str(exc.errors()[:3]))


@app.exception_handler(RedisError)
async def on_redis_down(_: Request, exc: RedisError):
    # окремого коду для черги в ErrorResponse немає, беремо найближчий
    return err(503, "SHARD_UNAVAILABLE", f"queue redis unavailable: {type(exc).__name__}", retry_after_s=2)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "dc": DC, "queue_mode": QUEUE_MODE, "admit_rate": ADMIT_RATE}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


class JoinRequest(BaseModel):
    sale_id: str = Field(pattern=SALE_PATTERN)
    user_id: int = Field(ge=1)


def status_body(sale_id: str, user_id: int, rank: int, admitted: float) -> dict:
    a = math.floor(admitted)
    body = {"sale_id": sale_id, "user_id": user_id, "admitted": rank < a,
            "position": 0 if rank < a else rank - a + 1}
    if body["admitted"]:
        body["token"], body["token_expires_at_ms"] = make_token(sale_id, user_id, clock_ms())
        body["poll_after_s"] = 0
    else:
        body["poll_after_s"] = min(5, max(1, math.ceil(body["position"] / max(ADMIT_RATE, 0.001))))
    return body


@app.post("/api/queue/join")
async def join(body: JoinRequest):
    s = body.sale_id
    rank, admitted = await app.state.redis.eval(
        JOIN_LUA, 4, k_queue(s), k_seq(s), K_SALES, k_admitted(s), str(body.user_id), s)
    return status_body(s, body.user_id, int(rank), float(admitted))


@app.get("/api/queue/status")
async def status(sale_id: str = Query(pattern=SALE_PATTERN), user_id: int = Query(ge=1)):
    async with app.state.redis.pipeline(transaction=False) as p:
        rank, admitted = await p.zrank(k_queue(sale_id), str(user_id)).get(k_admitted(sale_id)).execute()
    if rank is None:
        return err(404, "NOT_FOUND", "not in queue, call /api/queue/join first")
    return status_body(sale_id, user_id, int(rank), float(admitted or 0))


@app.get("/check")
async def check(x_admission_token: str | None = Header(default=None)):
    result = verify_token(x_admission_token, clock_ms())
    m.check_total.labels(DC, result).inc()
    if result == "ok":
        return Response(status_code=200)
    return err(401, "ADMISSION_REQUIRED", f"admission token {result}")
