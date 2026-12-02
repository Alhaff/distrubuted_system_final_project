"""Тести Admission проти Redis dc-a (REDIS_QUEUE_ADDR, за замовчуванням 127.0.0.1:16379).

Ключі тестів відокремлені від живого контейнера admission: власні queue:sales і admission:leader
(інакше живий лідер допускав би тестові черги зі своїм ADMIT_RATE).
"""
import os
import uuid

os.environ.setdefault("ADMISSION_SECRET", "test-secret")
os.environ.setdefault("QUEUE_MODE", "global")
os.environ.setdefault("REDIS_QUEUE_ADDR", "127.0.0.1:16379")

import httpx  # noqa: E402
import pytest  # noqa: E402

from app import main  # noqa: E402


@pytest.fixture
def ns(monkeypatch):
    tag = uuid.uuid4().hex[:8]
    monkeypatch.setattr(main, "K_SALES", f"test:{tag}:sales")
    monkeypatch.setattr(main, "LEADER_KEY", f"test:{tag}:leader")
    return tag


@pytest.fixture
async def client(ns):
    main.app.state.run_ticker = False
    async with main.app.router.lifespan_context(main.app):
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
        r = main.app.state.redis
        for sale in await r.smembers(main.K_SALES):
            await r.delete(main.k_queue(sale), main.k_seq(sale), main.k_admitted(sale))
        await r.delete(main.K_SALES, main.LEADER_KEY)


@pytest.fixture
def sale(ns):
    return f"test-{ns}"
