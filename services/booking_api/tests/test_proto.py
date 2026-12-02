"""JSON і application/x-protobuf (contracts/booking.proto) дають однакові відповіді."""
import uuid

from common import booking_pb2 as pb

PROTO = "application/x-protobuf"
PH = {"Content-Type": PROTO, "Accept": PROTO}


def hold_dict(m: pb.HoldResponse) -> dict:
    return {"hold_id": m.hold_id, "order_id": m.order_id, "trip_id": m.trip_id, "wagon_no": m.wagon_no,
            "seats": list(m.seats), "expires_at_ms": m.expires_at_ms, "amount_kop": m.amount_kop,
            "replayed": m.replayed}


def pay_dict(m: pb.PayResponse) -> dict:
    return {"order_id": m.order_id, "status": pb.OrderStatus.Name(m.status),
            "tickets": [{"ticket_id": t.ticket_id, "wagon_no": t.wagon_no, "seat_no": t.seat_no,
                         "passenger_name": t.passenger_name, "price_kop": t.price_kop} for t in m.tickets]}


async def hold_json(client, trip, seats, key):
    return await client.post(f"/api/booking/trips/{trip}/holds",
                             json={"trip_id": trip, "wagon_no": 5, "seats": seats, "user_id": 7},
                             headers={"Idempotency-Key": key})


async def hold_proto(client, trip, seats, key, accept=PROTO):
    body = pb.HoldRequest(trip_id=trip, wagon_no=5, seats=seats, user_id=7).SerializeToString()
    return await client.post(f"/api/booking/trips/{trip}/holds", content=body,
                             headers={"Idempotency-Key": key, "Content-Type": PROTO, "Accept": accept})


async def test_same_hold_json_and_proto(client, trip):
    k1, k2 = str(uuid.uuid4()), str(uuid.uuid4())
    j = await hold_json(client, trip, [3, 4], k1)
    p = await hold_proto(client, trip, [5, 6], k2)
    assert (j.status_code, p.status_code) == (201, 201)
    assert p.headers["content-type"] == PROTO
    jd, pd = j.json(), hold_dict(pb.HoldResponse.FromString(p.content))
    ignore = {"hold_id", "order_id", "seats", "expires_at_ms"}
    assert {k: v for k, v in jd.items() if k not in ignore} == {k: v for k, v in pd.items() if k not in ignore}
    assert set(jd) == set(pd)

    # той самий hold (той самий ключ і тіло) іншим форматом: однакова відповідь
    jp = await hold_proto(client, trip, [3, 4], k1)
    pj = await hold_json(client, trip, [5, 6], k2)
    assert (jp.status_code, pj.status_code) == (200, 200)
    assert hold_dict(pb.HoldResponse.FromString(jp.content)) == {**jd, "replayed": True}
    assert pj.json() == {**pd, "replayed": True}

    # proto-запит з JSON-відповіддю (Accept за замовчуванням)
    r = await hold_proto(client, trip, [3, 4], k1, accept="*/*")
    assert r.headers["content-type"] == "application/json" and r.json() == {**jd, "replayed": True}


async def test_pay_json_and_proto(client, trip):
    hj = (await hold_json(client, trip, [10], str(uuid.uuid4()))).json()
    hp = hold_dict(pb.HoldResponse.FromString((await hold_proto(client, trip, [11], str(uuid.uuid4()))).content))

    rj = await client.post(f"/api/booking/trips/{trip}/orders/{hj['order_id']}/pay",
                           json={"trip_id": trip, "order_id": hj["order_id"],
                                 "passengers": [{"seat_no": 10, "name": "Іван"}]},
                           headers={"Idempotency-Key": str(uuid.uuid4())})
    body = pb.PayRequest(trip_id=trip, order_id=hp["order_id"],
                         passengers=[pb.Passenger(seat_no=11, name="Іван")]).SerializeToString()
    rp = await client.post(f"/api/booking/trips/{trip}/orders/{hp['order_id']}/pay", content=body,
                           headers={"Idempotency-Key": str(uuid.uuid4()), **PH})
    assert (rj.status_code, rp.status_code) == (200, 200)
    dj, dp = rj.json(), pay_dict(pb.PayResponse.FromString(rp.content))
    assert dj["status"] == dp["status"] == "TICKETED"
    tj, tp = dj["tickets"][0], dp["tickets"][0]
    assert {k: tj[k] for k in tp if k not in ("ticket_id", "seat_no")} == \
        {k: v for k, v in tp.items() if k not in ("ticket_id", "seat_no")}


async def test_proto_errors(client, trip):
    assert (await hold_proto(client, trip, [20], str(uuid.uuid4()))).status_code == 201
    r = await hold_proto(client, trip, [20, 21], str(uuid.uuid4()))
    assert r.status_code == 409 and r.headers["content-type"] == PROTO
    e = pb.ErrorResponse.FromString(r.content)
    assert (e.code, list(e.unavailable_seats)) == ("SEAT_TAKEN", [20])

    bad = await client.post(f"/api/booking/trips/{trip}/holds", content=b"\xff\xff\xff",
                            headers={"Idempotency-Key": "x", **PH})
    assert bad.status_code == 400 and pb.ErrorResponse.FromString(bad.content).code == "VALIDATION_ERROR"
    # 5 місць: та сама валідація, що й для JSON
    r = await hold_proto(client, trip, [1, 2, 3, 4, 5], str(uuid.uuid4()))
    assert r.status_code == 400


async def test_request_bytes_metric(client, trip):
    await hold_proto(client, trip, [30], str(uuid.uuid4()))
    await hold_json(client, trip, [31], str(uuid.uuid4()))
    text = (await client.get("/metrics")).text
    lines = [ln for ln in text.splitlines() if ln.startswith("http_request_bytes_count")
             and "/holds" in ln]
    assert any('format="proto"' in ln for ln in lines) and any('format="json"' in ln for ln in lines)
