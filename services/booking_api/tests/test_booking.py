import asyncio
import uuid

import pytest


def hold_url(trip):
    return f"/api/booking/trips/{trip}/holds"


async def hold(client, trip, seats, user=1, key=None, wagon=5):
    return await client.post(
        hold_url(trip), json={"trip_id": trip, "wagon_no": wagon, "seats": seats, "user_id": user},
        headers={"Idempotency-Key": key or str(uuid.uuid4())})


async def pay(client, trip, order_id, seats, key=None):
    return await client.post(
        f"/api/booking/trips/{trip}/orders/{order_id}/pay",
        json={"trip_id": trip, "order_id": order_id,
              "passengers": [{"seat_no": s, "name": f"P{s}"} for s in seats]},
        headers={"Idempotency-Key": key or str(uuid.uuid4())})


def seat_rows(db, trip, seats):
    return db.execute(
        "SELECT seat_no, status::text, hold_id FROM seat_inventory "
        "WHERE trip_id = %s AND wagon_no = 5 AND seat_no = ANY(%s) ORDER BY seat_no",
        (trip, seats)).fetchall()


def events(db, trip):
    return db.execute(
        "SELECT type::text, convert_from(payload, 'UTF8')::jsonb FROM outbox WHERE trip_id = %s ORDER BY event_id",
        (trip,)).fetchall()


# ------------------------------------------------------------------ hold
async def test_hold_ok(client, db, trip):
    r = await hold(client, trip, [15, 14])
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["seats"] == [14, 15] and j["amount_kop"] == 100000 and j["replayed"] is False

    rows = seat_rows(db, trip, [14, 15])
    assert [(s, st) for s, st, _ in rows] == [(14, "HELD"), (15, "HELD")]
    assert all(str(h) == j["hold_id"] for _, _, h in rows)
    order = db.execute("SELECT status::text, hold_id FROM orders WHERE trip_id = %s AND order_id = %s",
                       (trip, j["order_id"])).fetchone()
    assert order[0] == "CREATED" and str(order[1]) == j["hold_id"]
    ev = events(db, trip)
    assert [t for t, _ in ev] == ["SeatHeld"]
    assert ev[0][1]["seats"] == [14, 15] and ev[0][1]["type"] == "SEAT_HELD"


async def test_two_parallel_holds_one_wins(client, db, trip):
    r1, r2 = await asyncio.gather(hold(client, trip, [7], user=1), hold(client, trip, [7], user=2))
    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [201, 409], (r1.text, r2.text)
    loser = r1 if r1.status_code == 409 else r2
    assert loser.json()["code"] == "SEAT_TAKEN" and loser.json()["unavailable_seats"] == [7]
    assert db.execute("SELECT count(*) FROM holds WHERE trip_id = %s", (trip,)).fetchone()[0] == 1


async def test_many_parallel_overlapping_holds(client, db, trip):
    """20 конкурентних hold на перетинні набори місць: жодне місце не захоплено двічі."""
    sets = [[1, 2], [2, 3], [3, 4], [4, 5], [1, 5]] * 4
    rs = await asyncio.gather(*(hold(client, trip, s, user=i) for i, s in enumerate(sets)))
    assert {r.status_code for r in rs} <= {201, 409}
    won = [r.json() for r in rs if r.status_code == 201]
    taken = [s for w in won for s in w["seats"]]
    assert len(taken) == len(set(taken))
    held = db.execute("SELECT count(*) FROM seat_inventory WHERE trip_id = %s AND status = 'HELD'",
                      (trip,)).fetchone()[0]
    assert held == len(taken)


async def test_all_or_nothing(client, db, trip):
    assert (await hold(client, trip, [10])).status_code == 201
    r = await hold(client, trip, [9, 10, 11], user=2)
    assert r.status_code == 409 and r.json()["unavailable_seats"] == [10]
    assert [st for _, st, _ in seat_rows(db, trip, [9, 11])] == ["FREE", "FREE"]


async def test_idempotent_replay(client, db, trip):
    key = str(uuid.uuid4())
    r1 = await hold(client, trip, [20, 21], key=key)
    r2 = await hold(client, trip, [21, 20], key=key)
    assert r1.status_code == 201 and r2.status_code == 200
    assert r2.json()["replayed"] is True
    assert r2.json()["hold_id"] == r1.json()["hold_id"]
    assert r2.json()["order_id"] == r1.json()["order_id"]
    n = db.execute("SELECT (SELECT count(*) FROM holds WHERE trip_id = %(t)s),"
                   " (SELECT count(*) FROM orders WHERE trip_id = %(t)s),"
                   " (SELECT count(*) FROM outbox WHERE trip_id = %(t)s)", {"t": trip}).fetchone()
    assert n == (1, 1, 1)


async def test_idempotent_parallel_same_key(client, db, trip):
    key = str(uuid.uuid4())
    rs = await asyncio.gather(*(hold(client, trip, [30], key=key) for _ in range(5)))
    assert sorted(r.status_code for r in rs) == [200, 200, 200, 200, 201], [r.text for r in rs]
    assert len({r.json()["hold_id"] for r in rs}) == 1
    assert db.execute("SELECT count(*) FROM orders WHERE trip_id = %s", (trip,)).fetchone()[0] == 1


async def test_idempotency_key_reused_other_body(client, trip):
    key = str(uuid.uuid4())
    assert (await hold(client, trip, [22], key=key)).status_code == 201
    r = await hold(client, trip, [23], key=key)
    assert r.status_code == 422 and r.json()["code"] == "IDEMPOTENCY_KEY_REUSED"


async def test_validation(client, trip):
    r = await client.post(hold_url(trip), json={"trip_id": trip, "wagon_no": 5, "seats": [1], "user_id": 1})
    assert r.status_code == 400  # немає Idempotency-Key
    r = await hold(client, trip, [1, 2, 3, 4, 5])
    assert r.status_code == 400 and r.json()["code"] == "VALIDATION_ERROR"
    r = await client.post(hold_url(trip), json={"trip_id": trip + 1, "wagon_no": 5, "seats": [1], "user_id": 1},
                          headers={"Idempotency-Key": "x"})
    assert r.status_code == 400


async def test_expired_hold_can_be_taken(client, db, trip, clock):
    r1 = await hold(client, trip, [12, 13], user=1)
    assert r1.status_code == 201
    assert (await hold(client, trip, [13], user=2)).status_code == 409

    clock.shift(minutes=11)   # TTL 10 хв минув, Hold Expirer ще не пройшов
    r2 = await hold(client, trip, [13], user=2)
    assert r2.status_code == 201, r2.text
    assert str(seat_rows(db, trip, [13])[0][2]) == r2.json()["hold_id"]

    ev = events(db, trip)
    assert [t for t, _ in ev] == ["SeatHeld", "SeatReleased", "SeatHeld"]
    assert ev[1][1]["reason"] == "RELEASE_EXPIRED_TAKEOVER"
    assert ev[1][1]["hold_id"] == r1.json()["hold_id"] and ev[1][1]["seats"] == [13]

    # перший користувач запізнився з оплатою: гроші не списуємо, 410
    r = await pay(client, trip, r1.json()["order_id"], [12, 13])
    assert r.status_code == 410 and r.json()["code"] == "HOLD_EXPIRED"


# ------------------------------------------------------------------ pay / confirm
async def test_pay_confirm(client, db, trip):
    h = (await hold(client, trip, [1, 2])).json()
    key = str(uuid.uuid4())
    r = await pay(client, trip, h["order_id"], [1, 2], key=key)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["status"] == "TICKETED" and [t["seat_no"] for t in j["tickets"]] == [1, 2]
    assert all(t["price_kop"] == 50000 and t["status"] == "ACTIVE" for t in j["tickets"])
    assert [st for _, st, _ in seat_rows(db, trip, [1, 2])] == ["SOLD", "SOLD"]
    assert [t for t, _ in events(db, trip)] == ["SeatHeld", "SeatSold"]

    # повтор оплати з тим самим ключем: ті самі квитки, без нового платежу
    r2 = await pay(client, trip, h["order_id"], [1, 2], key=key)
    assert r2.status_code == 200 and r2.json()["tickets"] == j["tickets"]
    assert db.execute("SELECT count(*) FROM payments WHERE trip_id = %s", (trip,)).fetchone()[0] == 1

    o = (await client.get(f"/api/booking/trips/{trip}/orders/{h['order_id']}")).json()
    assert o["status"] == "TICKETED" and len(o["tickets"]) == 2


async def test_pay_hold_lost_is_refunded(client, db, trip, clock):
    """Оплата пройшла, а місце вже забрали: confirm бачить чужий hold_id, компенсація."""
    h1 = (await hold(client, trip, [3, 4], user=1)).json()
    # платіж зареєстровано до прострочення (PAYMENT_PENDING), але відповідь провайдера затрималась
    db.execute("INSERT INTO payments (trip_id, payment_id, order_id, idempotency_key, amount_uah, "
               "status, created_at, updated_at) VALUES (%s, %s, %s, 'k-late', 1000, 'PENDING', now(), now())",
               (trip, uuid.uuid4(), h1["order_id"]))
    clock.shift(minutes=11)
    h2 = await hold(client, trip, [4], user=2)
    assert h2.status_code == 201
    # hold 1 перехоплено (EXPIRED), тож повторна оплата не дійде до confirm
    r = await pay(client, trip, h1["order_id"], [3, 4], key="k-late")
    assert r.status_code == 410

    # сценарій саме з confirm: hold ще ACTIVE у holds, але місце вже за іншим hold_id
    h3 = (await hold(client, trip, [5, 6], user=3)).json()
    # uuid параметром: Citus не дозволяє VOLATILE-функції (gen_random_uuid) в UPDATE розподіленої таблиці
    db.execute("UPDATE seat_inventory SET hold_id = %s WHERE trip_id = %s AND seat_no = 6", (uuid.uuid4(), trip))
    r = await pay(client, trip, h3["order_id"], [5, 6])
    assert r.status_code == 410, r.text
    st = db.execute("SELECT status::text FROM orders WHERE trip_id = %s AND order_id = %s",
                    (trip, h3["order_id"])).fetchone()[0]
    assert st == "REFUNDED"
    assert seat_rows(db, trip, [5])[0][1] == "FREE"   # решту місць hold звільнено
    assert db.execute("SELECT count(*) FROM tickets WHERE trip_id = %s", (trip,)).fetchone()[0] == 0


async def test_pay_wrong_passengers(client, trip):
    h = (await hold(client, trip, [8])).json()
    r = await pay(client, trip, h["order_id"], [9])
    assert r.status_code == 400


# ------------------------------------------------------------------ cancel
async def test_cancel_hold(client, db, trip):
    h = (await hold(client, trip, [25, 26])).json()
    url = f"/api/booking/trips/{trip}/holds/{h['hold_id']}"
    assert (await client.delete(url)).status_code == 204
    assert [st for _, st, _ in seat_rows(db, trip, [25, 26])] == ["FREE", "FREE"]
    assert (await client.delete(url)).status_code == 204          # повторний DELETE
    ev = events(db, trip)
    assert [t for t, _ in ev] == ["SeatHeld", "SeatReleased"] and ev[1][1]["reason"] == "RELEASE_CANCELLED"
    assert (await hold(client, trip, [25], user=2)).status_code == 201
    assert (await client.delete(f"/api/booking/trips/{trip}/holds/{uuid.uuid4()}")).status_code == 404


async def test_metrics(client, trip):
    await hold(client, trip, [33])
    body = (await client.get("/metrics")).text
    for name in ("booking_hold_total", "booking_hold_seconds_bucket", "http_requests_total",
                 "booking_db_pool_in_use", "booking_pay_total"):
        assert name in body
    assert 'route="/api/booking/trips/{trip_id}/holds"' in body


# ------------------------------------------------------------------ refund
def refund_url(trip, ticket_id):
    return f"/api/booking/trips/{trip}/tickets/{ticket_id}/refund"


async def test_refund_ticket(client, db, trip):
    h = (await hold(client, trip, [16, 17])).json()
    tickets = (await pay(client, trip, h["order_id"], [16, 17])).json()["tickets"]
    t16, t17 = tickets

    r = await client.post(refund_url(trip, t16["ticket_id"]), headers={"Idempotency-Key": "r1"})
    assert r.status_code == 200, r.text
    assert r.json() == {**t16, "status": "REFUNDED"}
    assert [st for _, st, _ in seat_rows(db, trip, [16, 17])] == ["FREE", "SOLD"]
    # у замовленні лишився ACTIVE квиток: замовлення і платіж ще не REFUNDED
    q = "SELECT o.status::text, p.status::text FROM orders o JOIN payments p USING (trip_id, order_id) " \
        "WHERE o.trip_id = %s AND o.order_id = %s"
    assert db.execute(q, (trip, h["order_id"])).fetchone() == ("TICKETED", "SUCCEEDED")

    # повтор: 200, той самий квиток, без нової події
    r2 = await client.post(refund_url(trip, t16["ticket_id"]), headers={"Idempotency-Key": "r1"})
    assert r2.status_code == 200 and r2.json() == r.json()

    assert (await client.post(refund_url(trip, t17["ticket_id"]), headers={"Idempotency-Key": "r2"})).status_code == 200
    assert db.execute(q, (trip, h["order_id"])).fetchone() == ("REFUNDED", "REFUNDED")
    assert [st for _, st, _ in seat_rows(db, trip, [16, 17])] == ["FREE", "FREE"]

    ev = events(db, trip)
    assert [t for t, _ in ev] == ["SeatHeld", "SeatSold", "SeatReleased", "SeatReleased"]
    assert [(e["reason"], e["seats"], e["hold_id"]) for _, e in ev[2:]] == [
        ("RELEASE_REFUND", [16], h["hold_id"]), ("RELEASE_REFUND", [17], h["hold_id"])]

    # місце знову продається
    assert (await hold(client, trip, [16], user=2)).status_code == 201
    assert (await client.post(refund_url(trip, uuid.uuid4()), headers={"Idempotency-Key": "r3"})).status_code == 404
    assert (await client.post(refund_url(trip, t16["ticket_id"]))).status_code == 400   # без ключа


# ------------------------------------------------------------------ INVENTORY_KEY=trip_wagon (E4)
async def test_hold_trip_wagon(client, db, trip, monkeypatch):
    from app import main
    monkeypatch.setattr(main.app.state.inventory, "key", "trip_wagon")   # PgInventory (S9)
    tw = trip * 32 + 5
    db.execute("""INSERT INTO seat_inventory_tw (trip_wagon, trip_id, wagon_no, seat_no, seat_class, price_uah)
                  SELECT %s, %s, 5, s, 'К', 500 FROM generate_series(1, 36) s""", (tw, trip))
    try:
        key = str(uuid.uuid4())
        r1 = await hold(client, trip, [7, 8], user=1, key=key)
        assert r1.status_code == 201, r1.text
        r2 = await hold(client, trip, [8, 9], user=2)
        assert r2.status_code == 409 and r2.json()["unavailable_seats"] == [8]
        r3 = await hold(client, trip, [8, 7], user=1, key=key)
        assert r3.status_code == 200 and r3.json() == {**r1.json(), "replayed": True}

        rows = db.execute("SELECT seat_no, status::text, hold_id::text FROM seat_inventory_tw "
                          "WHERE trip_wagon = %s AND status <> 'FREE' ORDER BY seat_no", (tw,)).fetchall()
        assert rows == [(7, "HELD", r1.json()["hold_id"]), (8, "HELD", r1.json()["hold_id"])]
        # таблиці trip_id не змінились
        assert db.execute("SELECT count(*) FROM seat_inventory WHERE trip_id = %s AND status <> 'FREE'",
                          (trip,)).fetchone()[0] == 0
        n = db.execute("SELECT (SELECT count(*) FROM holds_tw WHERE trip_wagon = %(tw)s), "
                       "(SELECT count(*) FROM orders_tw WHERE trip_wagon = %(tw)s), "
                       "(SELECT count(*) FROM outbox_tw WHERE trip_wagon = %(tw)s)", {"tw": tw}).fetchone()
        assert n[0] == n[1] == n[2] >= 1
        assert (await hold(client, trip, [1], key=key)).status_code == 422   # той самий ключ, інше тіло
    finally:
        for t in ("seat_inventory_tw", "holds_tw", "orders_tw", "outbox_tw"):
            db.execute(f"DELETE FROM {t} WHERE trip_wagon = %s", (tw,))
