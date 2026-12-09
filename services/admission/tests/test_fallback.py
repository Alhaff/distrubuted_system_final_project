"""Аварійний режим черги (E7): глобальний Redis недоступний, екземпляр переходить на локальний."""
import httpx
import pytest

from app import main


@pytest.fixture
async def dual(ns, monkeypatch):
    """Клієнт, у якого "глобальний" Redis недосяжний (порт без сервера), а локальний живий."""
    monkeypatch.setattr(main, "FALLBACK", True)
    monkeypatch.setattr(main, "LOCAL_ADDR", main.REDIS_ADDR)
    monkeypatch.setattr(main, "REDIS_ADDR", "127.0.0.1:1")
    main.app.state.run_ticker = False
    async with main.app.router.lifespan_context(main.app):
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
        r = main.app.state.local
        for sale in await r.smembers(main.K_SALES):
            await r.delete(main.k_queue(sale), main.k_seq(sale), main.k_admitted(sale))
        await r.delete(main.K_SALES, main.LEADER_KEY)


async def test_join_falls_back_to_local(dual):
    r = await dual.post("/api/queue/join", json={"sale_id": "fb", "user_id": 7})
    assert r.status_code == 200, r.text
    assert r.json()["position"] == 1
    q = main.app.state.q
    assert q.degraded
    assert q.rate() == pytest.approx(main.ADMIT_RATE / main.N_DCS)
    assert (await dual.get("/healthz")).json()["queue_degraded"] is True


async def test_status_rejoins_unknown_user_after_switch(dual):
    await dual.post("/api/queue/join", json={"sale_id": "fb", "user_id": 1})
    # користувач 2 стояв у глобальній черзі, локальна його не знає: замість 404 стає в кінець
    r = await dual.get("/api/queue/status", params={"sale_id": "fb", "user_id": 2})
    assert r.status_code == 200, r.text
    assert r.json()["position"] == 2


async def test_ticker_admits_from_local_and_recovers(dual, monkeypatch):
    q = main.app.state.q
    await dual.post("/api/queue/join", json={"sale_id": "fb", "user_id": 1})
    assert q.degraded
    await main.tick(q.local, 5)
    r = await dual.get("/api/queue/status", params={"sale_id": "fb", "user_id": 1})
    assert r.json()["admitted"] is True and r.json()["token"]
    # глобальний знову відповідає: RECOVER_AFTER успішних тактів і повернення
    for _ in range(main.RECOVER_AFTER):
        q.ok()
    assert not q.degraded
    assert q.recently_switched()


def test_failed_needs_several_ticks():
    q = main.Queue(main=object(), local=object())
    q.failed()
    assert not q.degraded
    for _ in range(main.FAIL_AFTER - 1):
        q.failed()
    assert q.degraded


def test_no_local_never_degrades():
    q = main.Queue(main=object(), local=None)
    for _ in range(10):
        q.failed()
    assert not q.degraded


async def test_hanging_main_does_not_stall_ticker(dual, monkeypatch):
    """Глобальний Redis за розділом мережі не відповідає зовсім: крок черги все одно щосекунди."""
    import asyncio, time
    q = main.app.state.q
    q.switch(True)

    async def hang():
        await asyncio.sleep(30)
    monkeypatch.setattr(q.main, "ping", hang)
    monkeypatch.setattr(main, "MAIN_TIMEOUT_S", 0.2)
    monkeypatch.setattr(main, "TICK_S", 0.1)
    await dual.post("/api/queue/join", json={"sale_id": "fb", "user_id": 1})
    task = asyncio.create_task(main.ticker(q))
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < 3:
            r = await dual.get("/api/queue/status", params={"sale_id": "fb", "user_id": 1})
            if r.json()["admitted"]:
                break
            await asyncio.sleep(0.05)
    finally:
        task.cancel()
    assert r.json()["admitted"], r.text
    assert time.monotonic() - t0 < 1.5
