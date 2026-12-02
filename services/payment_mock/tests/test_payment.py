"""Payment Mock без мережі: ASGI-транспорт httpx, параметри підміняються в модулі."""
import asyncio
import uuid

import httpx
import pytest

from app import main


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(main, "DELAY_MIN_MS", 0)
    monkeypatch.setattr(main, "DELAY_MAX_MS", 0)
    monkeypatch.setattr(main, "FAIL_RATE", 0)
    monkeypatch.setattr(main, "TIMEOUT_RATE", 0)
    monkeypatch.setattr(main, "HANG_S", 0.5)
    main.results.clear()


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://pm") as c:
        yield c


def body():
    return {"order_id": str(uuid.uuid4()), "amount_kop": 12345}


def metric(result: str) -> float:
    return main.m.payment_requests_total.labels(main.DC, result)._value.get()


async def test_success(client):
    r = await client.post("/payments", json=body(), headers={"Idempotency-Key": "k1"})
    assert r.status_code == 200
    assert r.json()["status"] == "SUCCEEDED" and r.json()["provider_ref"]


async def test_missing_key(client):
    r = await client.post("/payments", json=body())
    assert r.status_code == 400


async def test_replay_same_result(client, monkeypatch):
    monkeypatch.setattr(main, "FAIL_RATE", 1.0)
    before = metric("replay")
    b = body()
    r1 = await client.post("/payments", json=b, headers={"Idempotency-Key": "k2"})
    monkeypatch.setattr(main, "FAIL_RATE", 0.0)
    r2 = await client.post("/payments", json=b, headers={"Idempotency-Key": "k2"})
    assert r1.json() == r2.json() and r1.json()["status"] == "FAILED"
    assert metric("replay") == before + 1


async def test_parallel_same_key(client, monkeypatch):
    monkeypatch.setattr(main, "DELAY_MIN_MS", 100)
    monkeypatch.setattr(main, "DELAY_MAX_MS", 100)
    b = body()
    rs = await asyncio.gather(*[client.post("/payments", json=b, headers={"Idempotency-Key": "k3"})
                                for _ in range(5)])
    assert len({r.json()["provider_ref"] for r in rs}) == 1


async def test_timeout_then_retry_gets_result(client, monkeypatch):
    """Перша відповідь висить HANG_S, ретрай з тим самим ключем одразу отримує результат."""
    monkeypatch.setattr(main, "TIMEOUT_RATE", 1.0)
    before = metric("timeout")
    b = body()
    first = asyncio.create_task(client.post("/payments", json=b, headers={"Idempotency-Key": "k4"}))
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(asyncio.shield(first), 0.2)
    assert metric("timeout") == before + 1
    r = await asyncio.wait_for(client.post("/payments", json=b, headers={"Idempotency-Key": "k4"}), 0.2)
    assert r.status_code == 200 and r.json()["status"] == "SUCCEEDED"
    assert (await first).json() == r.json()


async def test_metrics(client):
    await client.post("/payments", json=body(), headers={"Idempotency-Key": "k5"})
    r = await client.get("/metrics")
    assert "payment_requests_total" in r.text
