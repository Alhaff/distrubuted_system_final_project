"""Кодек k6 (load/lib/proto.js) сумісний з protobuf Python (common/booking_pb2.py).

Потрібен node (ESM). Без node тест пропускається: у контейнері k6 той самий JS.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

from common import booking_pb2 as pb

PROTO_JS = pathlib.Path(__file__).resolve().parents[3] / "load" / "lib" / "proto.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node не знайдено")


def node(script: str, stdin: str = "") -> str:
    code = f"import * as p from {json.dumps(PROTO_JS.as_uri())};\n{script}"
    r = subprocess.run(["node", "--input-type=module", "-e", code], input=stdin, capture_output=True,
                       text=True, check=True, timeout=20)
    return r.stdout


def test_encode_requests():
    out = json.loads(node("""
        const hex = (b) => Buffer.from(new Uint8Array(b)).toString('hex');
        console.log(JSON.stringify({
          hold: hex(p.encodeHoldRequest({trip_id: 1234567890123, wagon_no: 5, seats: [1, 200, 36], user_id: 99999})),
          pay: hex(p.encodePayRequest({trip_id: 129, order_id: '0b6c7f1e-6f2e-4a51-9d1e-1f6b1c0f2a33',
                passengers: [{seat_no: 1, name: 'Іван Франко'}, {seat_no: 200, name: 'P 2 😀'}]})),
        }));"""))
    h = pb.HoldRequest.FromString(bytes.fromhex(out["hold"]))
    assert (h.trip_id, h.wagon_no, list(h.seats), h.user_id) == (1234567890123, 5, [1, 200, 36], 99999)
    assert bytes.fromhex(out["hold"]) == pb.HoldRequest(
        trip_id=1234567890123, wagon_no=5, seats=[1, 200, 36], user_id=99999).SerializeToString()
    p = pb.PayRequest.FromString(bytes.fromhex(out["pay"]))
    assert p.order_id == "0b6c7f1e-6f2e-4a51-9d1e-1f6b1c0f2a33"
    assert [(x.seat_no, x.name) for x in p.passengers] == [(1, "Іван Франко"), (200, "P 2 😀")]


def test_decode_responses():
    hold = pb.HoldResponse(hold_id="h-1", order_id="o-1", trip_id=129, wagon_no=3, seats=[5, 6],
                           expires_at_ms=1796211612313, amount_kop=90000, replayed=True)
    pay = pb.PayResponse(order_id="o-1", status=pb.TICKETED, tickets=[
        pb.Ticket(ticket_id="t-1", wagon_no=3, seat_no=5, passenger_name="Леся", price_kop=45000)])
    err = pb.ErrorResponse(code="SEAT_TAKEN", message="x", unavailable_seats=[5, 300])
    stdin = json.dumps({k: v.SerializeToString().hex() for k, v in
                        {"hold": hold, "pay": pay, "err": err}.items()})
    out = json.loads(node("""
        let s = ''; process.stdin.on('data', (d) => s += d); process.stdin.on('end', () => {
          const j = JSON.parse(s); const b = (h) => new Uint8Array(Buffer.from(h, 'hex')).buffer;
          console.log(JSON.stringify({hold: p.decodeHoldResponse(b(j.hold)), pay: p.decodePayResponse(b(j.pay)),
                                      err: p.decodeErrorResponse(b(j.err))}));
        });""", stdin))
    assert out["hold"] == {"hold_id": "h-1", "order_id": "o-1", "trip_id": 129, "wagon_no": 3, "seats": [5, 6],
                           "expires_at_ms": 1796211612313, "amount_kop": 90000, "replayed": True}
    assert out["pay"] == {"order_id": "o-1", "status": "TICKETED", "tickets": [
        {"ticket_id": "t-1", "wagon_no": 3, "seat_no": 5, "passenger_name": "Леся", "price_kop": 45000}]}
    assert (out["err"]["code"], out["err"]["unavailable_seats"]) == ("SEAT_TAKEN", [5, 300])
