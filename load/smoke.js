// Smoke через nginx: черга допуску, пошук, рейс, схема вагона, hold випадкових вільних місць гарячого рейсу, оплата.
// FORMAT=json|proto: кодування тіл hold і pay (load/lib/api.js, load/lib/proto.js).
// ADMISSION=on|off: on = кожен VU як окремий користувач один раз стає в чергу SALE_ID (за замовчуванням
// нова на кожен прогін), чекає допуску і перевикористовує токен; off = без токена (nginx теж має бути з ADMISSION=off).
// constant-arrival-rate: RATE ітерацій/с (кожна 4-5 запитів), DURATION. Усі запити з однієї IP, тому
// RATE x 5 має лишатись нижче limit_req (50 r/s, burst 100), інакше будуть 429. Черга додає 2-3 запити
// на VU один раз за прогін.
// 409 (місце зайняте) і 402 (відмова Payment Mock) очікувані. Idempotency-Key на кожну логічну
// спробу: повтор після мережевої помилки або 503 іде з тим самим ключем.
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';
import { uuidv4, pick, sample, hotTrips, kyivDate } from './lib/util.js';
import { Session, ADMISSION_ON } from './lib/queue.js';
import { FORMAT, postIdem as post, decode } from './lib/api.js';

const BASE = __ENV.BASE || 'http://127.0.0.1:18080';
const RATE = parseInt(__ENV.RATE || '8', 10);
const DURATION = __ENV.DURATION || '30s';

const serverErrors = new Counter('server_errors');     // будь-який 5xx
const rateLimited = new Counter('rate_limited');       // 429
const holdsOk = new Counter('holds_created');
const holdsConflict = new Counter('holds_conflict');   // 409, очікувано
const paysOk = new Counter('pays_ticketed');
const paysFailed = new Counter('pays_failed');         // 402, очікувано
const paysExpired = new Counter('pays_expired');       // 410
const noFreeSeats = new Counter('no_free_seats');
const admissionRejected = new Counter('admission_rejected');   // 401 від nginx або допуск не отримано

http.setResponseCallback(http.expectedStatuses(200, 201, 204, 402, 409, 410));

export const options = {
  scenarios: {
    smoke: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: Math.max(10, RATE * 3),
      maxVUs: Math.max(50, RATE * 20),
    },
  },
  thresholds: {
    server_errors: ['count==0'],
    rate_limited: ['count==0'],
    admission_rejected: ['count==0'],
    http_req_failed: ['rate<0.01'],
    checks: ['rate>0.99'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

function count(res) {
  if (res.status >= 500 || res.status === 0) serverErrors.add(1, { route: res.request.url });
  if (res.status === 429) rateLimited.add(1);
  return res;
}

let session = null;   // на VU: один користувач, один токен

// Повтор лише при обриві або 503, з тим самим Idempotency-Key (load/lib/api.js)
function postIdem(url, kind, body, headers) {
  const res = count(post(url, kind, body, { key: uuidv4(), headers }));
  if (res.status === 401) { admissionRejected.add(1); session.drop(); }
  return res;
}

export function setup() {
  const trips = [];
  for (const id of hotTrips()) {
    const r = http.get(`${BASE}/api/trips/${id}`);
    if (r.status !== 200) throw new Error(`trip ${id}: ${r.status} ${r.body}`);
    const t = r.json();
    // дата за Києвом: UTC+2 узимку, перевіряємо пошуком, інакше UTC+3
    let date = kyivDate(t.departure, 2);
    const q = (d) => http.get(`${BASE}/api/search?from=${t.from}&to=${t.to}&date=${d}`);
    if (!q(date).json('trips').some((x) => x.trip_id === id)) date = kyivDate(t.departure, 3);
    trips.push({ id, from: t.from, to: t.to, date, wagons: t.wagons.map((w) => w.no) });
  }
  const saleId = __ENV.SALE_ID || `smoke-${Date.now()}`;
  console.log(`FORMAT=${FORMAT} ADMISSION=${ADMISSION_ON ? 'on' : 'off'} sale_id=${saleId}`);
  return { trips, saleId };
}

export default function (data) {
  if (session === null) {
    // різні VU = різні користувачі (users 1..100000 з seed)
    const userId = 1 + ((__VU * 7919 + Math.floor(Math.random() * 1000) * 100) % 100000);
    session = new Session(BASE, data.saleId, userId, { onResponse: count });
  }
  const auth = session.headers();
  if (auth === null) { admissionRejected.add(1); return; }
  const trip = pick(data.trips);

  const s = count(http.get(`${BASE}/api/search?from=${trip.from}&to=${trip.to}&date=${trip.date}`,
    { tags: { name: 'search' } }));
  check(s, { 'search 200': (r) => r.status === 200 });

  const wagon = pick(trip.wagons);
  const sc = count(http.get(`${BASE}/api/trips/${trip.id}/wagons/${wagon}/seats`, { tags: { name: 'seats' } }));
  if (!check(sc, { 'seats 200': (r) => r.status === 200 })) return;
  const free = sc.json('seats').filter((x) => x.status === 'FREE').map((x) => x.no);
  if (free.length === 0) { noFreeSeats.add(1); return; }
  const seats = sample(free, Math.min(free.length, 1 + Math.floor(Math.random() * 2))).sort((a, b) => a - b);

  const userId = session.userId;
  const h = postIdem(`${BASE}/api/booking/trips/${trip.id}/holds`, 'hold',
    { trip_id: trip.id, wagon_no: wagon, seats, user_id: userId }, auth);
  check(h, { 'hold 201 or 409': (r) => r.status === 201 || r.status === 409 });
  if (h.status === 409) { holdsConflict.add(1); return; }
  if (h.status !== 201) return;
  holdsOk.add(1);

  const hd = decode('hold', h);
  check(hd, { 'hold seats match': (x) => x.seats.join() === seats.join() && x.trip_id === trip.id });
  const orderId = hd.order_id;
  const p = postIdem(`${BASE}/api/booking/trips/${trip.id}/orders/${orderId}/pay`, 'pay', {
    trip_id: trip.id,
    order_id: orderId,
    passengers: seats.map((n) => ({ seat_no: n, name: `Passenger ${userId}-${n}` })),
  }, auth);
  check(p, { 'pay 200, 402 or 410': (r) => [200, 402, 410].includes(r.status) });
  if (p.status === 200) {
    paysOk.add(1);
    const pd = decode('pay', p);
    check(pd, { 'ticketed': (x) => x.status === 'TICKETED' && x.tickets.length === seats.length });
  } else if (p.status === 402) paysFailed.add(1);
  else if (p.status === 410) paysExpired.add(1);
}
