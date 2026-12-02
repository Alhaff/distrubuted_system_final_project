#!/usr/bin/env python3
"""Друкує адресу поточного PRIMARY rs0, як її бачить цей хост (S8).

    MONGO_RS_MEMBERS=127.0.0.1:17017,127.0.0.1:27017 python3 tools/mongo_primary.py

Члени rs0 записані як host.containers.internal:<порт>, з хоста це ім'я не резолвиться, тому кожен член
опитуємо з directConnection і беремо того, хто isWritablePrimary. Чекає до WAIT_S (за замовчуванням 0,
тобто одна спроба). Код виходу 1, якщо PRIMARY не знайдено (друкує перший член, щоб виклик із Makefile
не лишився з порожньою адресою).
"""
import os
import sys
import time

import pymongo


def find_primary(members: list[str]) -> str | None:
    for a in members:
        try:
            c = pymongo.MongoClient(a, directConnection=True, serverSelectionTimeoutMS=1500)
            try:
                if c.admin.command("hello").get("isWritablePrimary"):
                    return a
            finally:
                c.close()
        except pymongo.errors.PyMongoError:
            continue
    return None


def members_from_env() -> list[str]:
    raw = os.environ.get("MONGO_RS_MEMBERS") or os.environ.get("MONGO_ADDR") or "127.0.0.1:17017"
    return [m.strip().replace("host.containers.internal", "127.0.0.1") for m in raw.split(",") if m.strip()]


if __name__ == "__main__":
    members = members_from_env()
    deadline = time.time() + float(os.environ.get("WAIT_S", "0"))
    while True:
        p = find_primary(members)
        if p or time.time() >= deadline:
            break
        time.sleep(1)
    print(p or members[0])
    sys.exit(0 if p else 1)
