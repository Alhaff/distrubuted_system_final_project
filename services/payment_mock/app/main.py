"""Payment Mock (contracts/openapi.yaml /payments, contracts/roles.md "Payment Mock").

Результат платежу вирішується при першому запиті з даним Idempotency-Key і
зберігається в пам'яті. "Таймаут" лише затримує відповідь на PAYMENT_HANG_S
(довше за PAYMENT_TIMEOUT_S Booking API), сам платіж уже оброблено: ретрай
з тим самим ключем одразу отримує збережений результат (result=replay).
Так моделюється провайдер, у якого загубилась відповідь, а не платіж.

Змінні:
    PAYMENT_DELAY_MIN_MS, PAYMENT_DELAY_MAX_MS   рівномірна затримка (100, 800)
    PAYMENT_FAIL_RATE                            частка FAILED (0.10)
    PAYMENT_TIMEOUT_RATE                         частка таймаутів (0.05)
    PAYMENT_HANG_S                               скільки висить "таймаут" (5)
"""
import asyncio
import os
import random
import time
import uuid
from collections import OrderedDict

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from . import metrics as m

DC = m.DC


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


DELAY_MIN_MS = float(env("PAYMENT_DELAY_MIN_MS", "100"))
DELAY_MAX_MS = float(env("PAYMENT_DELAY_MAX_MS", "800"))
FAIL_RATE = float(env("PAYMENT_FAIL_RATE", "0.10"))
TIMEOUT_RATE = float(env("PAYMENT_TIMEOUT_RATE", "0.05"))
HANG_S = float(env("PAYMENT_HANG_S", "5"))
KEYS_MAX = 1_000_000   # межа пам'яті: найстаріші ключі витісняються

app = FastAPI(title="UZ Payment Mock")
# ключ -> Future[(status, provider_ref)]; Future, щоб паралельний повтор чекав той самий результат
results: "OrderedDict[str, asyncio.Future]" = OrderedDict()


class PaymentRequest(BaseModel):
    order_id: uuid.UUID
    amount_kop: int


def err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


@app.middleware("http")
async def observe(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if route not in ("/metrics", "/healthz"):
        m.http_requests_total.labels(DC, m.SERVICE, route, request.method, str(response.status_code)).inc()
        m.http_request_seconds.labels(DC, m.SERVICE, route, request.method).observe(time.perf_counter() - t0)
        size = request.headers.get("content-length")
        if size:
            m.http_request_bytes.labels(DC, m.SERVICE, route, "json").observe(int(size))
    return response


@app.exception_handler(RequestValidationError)
async def on_validation(_: Request, exc: RequestValidationError):
    return err(400, "VALIDATION_ERROR", str(exc.errors()[:3]))


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "dc": DC}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


async def delay() -> None:
    hi = max(DELAY_MIN_MS, DELAY_MAX_MS)
    d = random.uniform(DELAY_MIN_MS, hi) / 1000
    if d > 0:
        await asyncio.sleep(d)


@app.post("/payments")
async def payments(body: PaymentRequest, idempotency_key: str | None = Header(default=None)):
    if not idempotency_key or len(idempotency_key) > 64:
        return err(400, "VALIDATION_ERROR", "Idempotency-Key header required (<= 64 chars)")

    fut = results.get(idempotency_key)
    if fut is not None:
        results.move_to_end(idempotency_key)
        status, ref = await asyncio.shield(fut)
        m.payment_requests_total.labels(DC, "replay").inc()
        return {"provider_ref": ref, "status": status}

    fut = asyncio.get_running_loop().create_future()
    results[idempotency_key] = fut
    if len(results) > KEYS_MAX:
        results.popitem(last=False)

    await delay()
    status = "FAILED" if random.random() < FAIL_RATE else "SUCCEEDED"
    ref = f"pm-{uuid.uuid4()}"
    fut.set_result((status, ref))   # платіж оброблено, повтор уже бачить результат

    if random.random() < TIMEOUT_RATE:
        m.payment_requests_total.labels(DC, "timeout").inc()
        await asyncio.sleep(HANG_S)  # клієнт до цього моменту вже відвалився за таймаутом
    else:
        m.payment_requests_total.labels(DC, status.lower()).inc()
    return {"provider_ref": ref, "status": status}
