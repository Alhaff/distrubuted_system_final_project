"""Тести Search API на малому seed: data/seed.py --trips 10 --only mongo у окрему базу MONGO_DB=uz_test.

Mongo і Redis з dc-a (127.0.0.1:17017 з directConnection, 127.0.0.1:16379). Повний seed у базі uz не зачіпається.
"""
import os
import pathlib
import subprocess
import sys

os.environ.setdefault("MONGO_RS_MEMBERS", "127.0.0.1:17017")
os.environ.setdefault("MONGO_DIRECT", "1")
os.environ.setdefault("REDIS_ADDR", "127.0.0.1:16379")
os.environ["MONGO_DB"] = "uz_test"
os.environ["SEARCH_CACHE_TTL_S"] = "1"

import httpx  # noqa: E402
import pytest  # noqa: E402
import redis  # noqa: E402
from pymongo import MongoClient  # noqa: E402

from app import main  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
START_DATE = "2027-01-01"


@pytest.fixture(scope="session", autouse=True)
def small_seed():
    env = {**os.environ, "START_DATE": START_DATE, "SEED": "42"}
    subprocess.run([sys.executable, str(ROOT / "data" / "seed.py"), "--trips", "10", "--only", "mongo",
                    "--truncate"], env=env, check=True)
    host, _, port = os.environ["REDIS_ADDR"].rpartition(":")
    r = redis.Redis(host=host, port=int(port))
    for k in r.scan_iter(f"{main.CACHE_PREFIX}*"):
        r.delete(k)


@pytest.fixture
def mdb():
    c = MongoClient(f"mongodb://{os.environ['MONGO_RS_MEMBERS']}/?directConnection=true")
    yield c["uz_test"]
    c.close()


@pytest.fixture
async def client():
    async with main.app.router.lifespan_context(main.app):
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
