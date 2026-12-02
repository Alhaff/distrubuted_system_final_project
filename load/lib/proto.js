// Мінімальний кодек protobuf для k6 (contracts/booking.proto, пакет uz.booking.v1).
// В офіційному образі k6 немає protobuf для HTTP (k6/net/grpc лише для gRPC), тому кодуємо вручну:
// енкодери HoldRequest і PayRequest, декодер wire-формату для HoldResponse, PayResponse і ErrorResponse.
// Заздалегідь закодовані тіла не підходять: order_id у PayRequest приходить з відповіді hold, а місця
// вибираються під час прогону. Обмеження: лише невід'ємні цілі до 2^53 (trip_id, user_id, номери місць),
// цього досить для наших даних. Номери полів мають збігатися з booking.proto: при зміні контракту
// оновити тут; сумісність з protobuf Python перевіряє services/booking_api/tests/test_proto_js.py.

const VARINT = 0;
const LEN = 2;

function varint(out, v) {
  if (!Number.isSafeInteger(v) || v < 0) throw new Error(`proto.js: unsupported varint ${v}`);
  while (v >= 0x80) {
    out.push((v % 0x80) | 0x80);
    v = Math.floor(v / 0x80);
  }
  out.push(v);
}

function tag(out, field, wt) {
  varint(out, (field << 3) | wt);
}

function utf8(s) {
  const out = [];
  for (const ch of s) {
    const c = ch.codePointAt(0);
    if (c < 0x80) out.push(c);
    else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 63));
    else if (c < 0x10000) out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    else out.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
  }
  return out;
}

function fromUtf8(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length;) {
    const b = bytes[i];
    let c;
    let n;
    if (b < 0x80) { c = b; n = 1; } else if (b < 0xe0) { c = b & 31; n = 2; } else if (b < 0xf0) { c = b & 15; n = 3; } else { c = b & 7; n = 4; }
    for (let k = 1; k < n; k++) c = (c << 6) | (bytes[i + k] & 63);
    s += String.fromCodePoint(c);
    i += n;
  }
  return s;
}

// proto3: значення за замовчуванням (0, "", порожній список) не пишемо
function uint(out, field, v) {
  if (v) { tag(out, field, VARINT); varint(out, v); }
}

function str(out, field, s) {
  if (s) { const b = utf8(s); tag(out, field, LEN); varint(out, b.length); out.push(...b); }
}

function bytesField(out, field, b) {
  tag(out, field, LEN); varint(out, b.length); out.push(...b);
}

function packed(out, field, arr) {
  if (!arr || arr.length === 0) return;
  const b = [];
  for (const v of arr) varint(b, v);
  bytesField(out, field, b);
}

function toBuffer(arr) {
  return new Uint8Array(arr).buffer;
}

// HoldRequest { int64 trip_id = 1; int32 wagon_no = 2; repeated int32 seats = 3; int64 user_id = 4; }
export function encodeHoldRequest(m) {
  const out = [];
  uint(out, 1, m.trip_id);
  uint(out, 2, m.wagon_no);
  packed(out, 3, m.seats);
  uint(out, 4, m.user_id);
  return toBuffer(out);
}

// PayRequest { int64 trip_id = 1; string order_id = 2; repeated Passenger passengers = 3; }
// Passenger { int32 seat_no = 1; string name = 2; }
export function encodePayRequest(m) {
  const out = [];
  uint(out, 1, m.trip_id);
  str(out, 2, m.order_id);
  for (const p of m.passengers || []) {
    const b = [];
    uint(b, 1, p.seat_no);
    str(b, 2, p.name);
    bytesField(out, 3, b);
  }
  return toBuffer(out);
}

// Розбір wire-формату: {field: [values]}, varint -> number, LEN -> Uint8Array
function parse(buf) {
  const b = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  const fields = {};
  let i = 0;
  const readVarint = () => {
    let v = 0;
    let mul = 1;
    for (;;) {
      const x = b[i++];
      v += (x & 0x7f) * mul;
      if (x < 0x80) return v;
      mul *= 0x80;
    }
  };
  while (i < b.length) {
    const key = readVarint();
    const field = Math.floor(key / 8);
    const wt = key & 7;
    let v;
    if (wt === VARINT) v = readVarint();
    else if (wt === LEN) { const n = readVarint(); v = b.subarray(i, i + n); i += n; }
    else if (wt === 1) { v = b.subarray(i, i + 8); i += 8; }
    else if (wt === 5) { v = b.subarray(i, i + 4); i += 4; }
    else throw new Error(`proto.js: wire type ${wt}`);
    (fields[field] = fields[field] || []).push(v);
  }
  return fields;
}

const one = (f, n, d) => (f[n] ? f[n][f[n].length - 1] : d);
const s = (f, n) => (f[n] ? fromUtf8(one(f, n)) : '');

// packed repeated int32: окремий розбір послідовності varint
function unpack(f, n) {
  const out = [];
  for (const v of f[n] || []) {
    if (!(v instanceof Uint8Array)) { out.push(v); continue; }
    let x = 0;
    let mul = 1;
    for (const byte of v) {
      x += (byte & 0x7f) * mul;
      if (byte < 0x80) { out.push(x); x = 0; mul = 1; } else mul *= 0x80;
    }
  }
  return out;
}

export function decodeHoldResponse(buf) {
  const f = parse(buf);
  return {
    hold_id: s(f, 1), order_id: s(f, 2), trip_id: one(f, 3, 0), wagon_no: one(f, 4, 0),
    seats: unpack(f, 5), expires_at_ms: one(f, 6, 0), amount_kop: one(f, 7, 0), replayed: one(f, 8, 0) === 1,
  };
}

export const ORDER_STATUS = ['ORDER_STATUS_UNSPECIFIED', 'CREATED', 'PAYMENT_PENDING', 'PAID', 'TICKETED',
  'PAYMENT_FAILED', 'EXPIRED', 'REFUNDED'];

export function decodePayResponse(buf) {
  const f = parse(buf);
  return {
    order_id: s(f, 1),
    status: ORDER_STATUS[one(f, 2, 0)] || 'UNKNOWN',
    tickets: (f[3] || []).map((t) => {
      const g = parse(t);
      return { ticket_id: s(g, 1), wagon_no: one(g, 2, 0), seat_no: one(g, 3, 0), passenger_name: s(g, 4), price_kop: one(g, 5, 0) };
    }),
  };
}

export function decodeErrorResponse(buf) {
  const f = parse(buf);
  return { code: s(f, 1), message: s(f, 2), retry_after_s: one(f, 3, 0), unavailable_seats: unpack(f, 4) };
}
