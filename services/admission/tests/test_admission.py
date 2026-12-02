import asyncio

from app import main


async def join(c, sale, user):
    r = await c.post("/api/queue/join", json={"sale_id": sale, "user_id": user})
    assert r.status_code == 200, r.text
    return r.json()


async def status(c, sale, user):
    return await c.get("/api/queue/status", params={"sale_id": sale, "user_id": user})


async def test_queue_order_and_admission(client, sale):
    users = [42, 7, 1000, 3, 9]        # порядок приходу, не порядок id
    for i, u in enumerate(users):
        j = await join(client, sale, u)
        assert (j["position"], j["admitted"]) == (i + 1, False)
        assert "token" not in j
    # повторний join не змінює позицію
    assert (await join(client, sale, 1000))["position"] == 3

    assert await main.tick(main.app.state.redis, rate=2)
    got = [(await status(client, sale, u)).json() for u in users]
    assert [g["admitted"] for g in got] == [True, True, False, False, False]
    assert [g["position"] for g in got] == [0, 0, 1, 2, 3]
    assert got[0]["token"] and got[0]["token_expires_at_ms"] > main.clock_ms()

    # admitted не перевищує довжину черги, порожні ticks не накопичують запас
    for _ in range(5):
        await main.tick(main.app.state.redis, rate=2)
    assert float(await main.app.state.redis.get(main.k_admitted(sale))) == 5
    j = await join(client, sale, 77)
    assert (j["position"], j["admitted"]) == (1, False)


async def test_fractional_rate(client, sale):
    for u in range(1, 5):
        await join(client, sale, u)
    for _ in range(3):
        await main.tick(main.app.state.redis, rate=0.5)
    got = [(await status(client, sale, u)).json()["admitted"] for u in range(1, 5)]
    assert got == [True, False, False, False]


async def test_parallel_joins_unique_positions(client, sale):
    res = await asyncio.gather(*(join(client, sale, u) for u in range(1, 51)))
    assert sorted(r["position"] for r in res) == list(range(1, 51))


async def test_single_leader(client, sale, monkeypatch):
    r = main.app.state.redis
    assert await main.tick(r, rate=0)
    monkeypatch.setattr(main, "INSTANCE", "other-instance")
    assert not await main.tick(r, rate=0)     # лідер ще живий (TTL)
    await r.delete(main.LEADER_KEY)
    assert await main.tick(r, rate=0)


async def test_status_not_in_queue(client, sale):
    assert (await status(client, sale, 5)).status_code == 404
    r = await client.post("/api/queue/join", json={"sale_id": "bad sale!", "user_id": 1})
    assert r.status_code == 400


async def test_check_token(client, sale, monkeypatch):
    await join(client, sale, 11)
    await main.tick(main.app.state.redis, rate=1)
    token = (await status(client, sale, 11)).json()["token"]

    ok = await client.get("/check", headers={"X-Admission-Token": token})
    assert ok.status_code == 200
    assert (await client.get("/check")).status_code == 401
    r = await client.get("/check", headers={"X-Admission-Token": token[:-2] + "xx"})
    assert r.status_code == 401 and r.json()["code"] == "ADMISSION_REQUIRED"
    # підробка exp з тим самим підписом
    uid, exp, sale_b64, sig = token.split(".")
    forged = f"{uid}.{int(exp) + 10**9}.{sale_b64}.{sig}"
    assert (await client.get("/check", headers={"X-Admission-Token": forged})).status_code == 401
    # /check не ходить у Redis: працює навіть із закритим клієнтом
    await main.app.state.redis.aclose()
    assert (await client.get("/check", headers={"X-Admission-Token": token})).status_code == 200
    main.app.state.redis = main.connect()


async def test_expired_token_401(client, sale, monkeypatch):
    await join(client, sale, 12)
    await main.tick(main.app.state.redis, rate=1)
    token = (await status(client, sale, 12)).json()["token"]
    t = main.clock_ms()
    monkeypatch.setattr(main, "clock_ms", lambda: t + main.TOKEN_TTL_MS + 1)
    r = await client.get("/check", headers={"X-Admission-Token": token})
    assert r.status_code == 401 and "expired" in r.json()["message"]


async def test_metrics(client, sale):
    await join(client, sale, 1)
    await main.tick(main.app.state.redis, rate=1)
    text = (await client.get("/metrics")).text
    for name in ("admission_queue_length", "admission_admitted_total", "admission_admit_rate"):
        assert name in text
