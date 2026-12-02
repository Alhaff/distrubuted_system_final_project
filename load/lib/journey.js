// Шлях покупця (S10) для open_sale.js і regions.js: черга, пошук, схема вагона, hold з ретраями на 409
// на інші місця, оплата. Видані квитки пишуться в console.log рядками "TICKET <trip> <ticket> <order>"
// (k6 --console-output=results/<сценарій>/k6.log), оплати з невідомим результатом (обрив, 5xx після
// повторів) рядками "PAY_UNKNOWN <trip> <order>", відмови 402/410 "PAY_END <trip> <order> status=",
// кожна оплата перед запитом "PAY_START <trip> <order>";
// tools/invariant_checker.py --k6-log звіряє їх з tickets.
// Кожна ітерація = новий користувач зі своєю IP у X-Forwarded-For: nginx бере її через real_ip, і limit_req
// рахує користувача, а не контейнер k6 (без цього 50 r/s на всю IP генератора).
import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';
import exec from 'k6/execution';
import { uuidv4, pick, sample, kyivDate } from './util.js';
import { Session } from './queue.js';
import { postIdem as post, decode } from './api.js';

const HOLD_ATTEMPTS = parseInt(__ENV.HOLD_ATTEMPTS || '3', 10);
const QUEUE_MAX_WAIT_S = parseFloat(__ENV.QUEUE_MAX_WAIT_S || '60');
const USERS = 100000;   // users 1..100000 з seed (dataset.md)

export const m = {
  serverErrors: new Counter('server_errors'),       // будь-який 5xx або обрив
  rateLimited: new Counter('rate_limited'),         // 429
  admissionRejected: new Counter('admission_rejected'),
  queueWait: new Trend('queue_wait', true),         // від join до допуску
  holdsOk: new Counter('holds_created'),
  holdsConflict: new Counter('holds_conflict'),     // 409 на окрему спробу
  holdsGaveUp: new Counter('holds_gave_up'),        // усі HOLD_ATTEMPTS спроби 409
  noFreeSeats: new Counter('no_free_seats'),
  paysOk: new Counter('pays_ticketed'),
  paysFailed: new Counter('pays_failed'),           // 402, очікувано
  paysExpired: new Counter('pays_expired'),         // 410
  paysUnknown: new Counter('pays_unknown'),         // обрив або 5xx після повторів
  tickets: new Counter('tickets_issued'),
};

export function count(res) {
  if (res.status >= 500 || res.status === 0) m.serverErrors.add(1);
  if (res.status === 429) m.rateLimited.add(1);
  return res;
}

// Рейс для сценарію: from, to, дата за Києвом (перевіряємо пошуком UTC+2, інакше UTC+3), вагони
export function tripInfo(base, id) {
  const r = http.get(`${base}/api/trips/${id}`, { tags: { name: 'setup' } });
  if (r.status !== 200) throw new Error(`trip ${id}: ${r.status} ${r.body}`);
  const t = r.json();
  let date = kyivDate(t.departure, 2);
  const q = (d) => http.get(`${base}/api/search?from=${t.from}&to=${t.to}&date=${d}`, { tags: { name: 'setup' } });
  if (!q(date).json('trips').some((x) => x.trip_id === id)) date = kyivDate(t.departure, 3);
  return { id, from: t.from, to: t.to, date, wagons: t.wagons.map((w) => w.no) };
}

// Користувач на ітерацію і його синтетична IP. 7919 взаємно просте з 100000, тож перші 100 000 ітерацій
// сценарію = різні користувачі (черга: різні сценарії мають різні sale_id).
export function iterationUser() {
  const n = exec.scenario.iterationInTest;
  const userId = 1 + ((n * 7919) % USERS);
  const ip = `10.${200 + (n >> 16) % 50}.${(n >> 8) & 255}.${n & 255}`;
  return { userId, headers: { 'X-Forwarded-For': ip } };
}

export function runInfo(trips, extra = '') {
  console.log(`RUN_START ${Date.now()} trips=${trips.join(',')} ${extra}`);
}

export function runEnd() {
  console.log(`RUN_END ${Date.now()}`);
}

// Пошук і схема вагона (без допуску: пошук не за чергою). Повертає {wagon, free} або null.
export function browse(base, trip, headers, tags = {}) {
  const s = count(http.get(`${base}/api/search?from=${trip.from}&to=${trip.to}&date=${trip.date}`,
    { headers, tags: { name: 'search', ...tags } }));
  check(s, { 'search 200': (r) => r.status === 200 });
  const wagon = pick(trip.wagons);
  const sc = count(http.get(`${base}/api/trips/${trip.id}/wagons/${wagon}/seats`, { headers, tags: { name: 'seats', ...tags } }));
  if (!check(sc, { 'seats 200': (r) => r.status === 200 })) return null;
  const free = sc.json('seats').filter((x) => x.status === 'FREE').map((x) => x.no);
  return { wagon, free };
}

// Повний шлях одного користувача. opts: saleId, admission (bool), tags (наприклад region).
export function buy(base, trip, opts) {
  const tags = opts.tags || {};
  const { userId, headers: ipHeaders } = iterationUser();
  let auth = {};
  let session = null;
  if (opts.admission) {
    const t0 = Date.now();
    session = new Session(base, opts.saleId, userId, { onResponse: count, maxWaitS: QUEUE_MAX_WAIT_S, headers: ipHeaders });
    auth = session.headers();
    if (auth === null) { m.admissionRejected.add(1); return; }
    m.queueWait.add(Date.now() - t0);
  }
  const headers = { ...ipHeaders, ...auth };

  const b = browse(base, trip, ipHeaders, tags);
  if (b === null) return;
  let { wagon, free } = b;

  // hold: до HOLD_ATTEMPTS спроб, після 409 інші місця з тієї ж схеми (без уже спробуваних)
  let h = null;
  let seats = null;
  for (let i = 0; i < HOLD_ATTEMPTS; i++) {
    if (free.length === 0) { m.noFreeSeats.add(1); return; }
    seats = sample(free, Math.min(free.length, 1 + Math.floor(Math.random() * 2))).sort((a, b2) => a - b2);
    free = free.filter((x) => !seats.includes(x));
    h = count(post(`${base}/api/booking/trips/${trip.id}/holds`, 'hold',
      { trip_id: trip.id, wagon_no: wagon, seats, user_id: userId }, { key: uuidv4(), headers, tags }));
    if (h.status === 401) { m.admissionRejected.add(1); return; }
    if (h.status !== 409) break;
    m.holdsConflict.add(1, tags);
  }
  check(h, { 'hold 201 or 409': (r) => r.status === 201 || r.status === 409 });
  if (h.status === 409) { m.holdsGaveUp.add(1, tags); return; }
  if (h.status !== 201) return;
  m.holdsOk.add(1, tags);
  const hd = decode('hold', h);
  check(hd, { 'hold seats match': (x) => x.seats.join() === seats.join() && x.trip_id === trip.id });

  const orderId = hd.order_id;
  // до відповіді: якщо ітерацію перерве кінець тесту (gracefulStop), checker знатиме, що оплату почато
  console.log(`PAY_START ${trip.id} ${orderId}`);
  const p = count(post(`${base}/api/booking/trips/${trip.id}/orders/${orderId}/pay`, 'pay', {
    trip_id: trip.id,
    order_id: orderId,
    passengers: seats.map((n) => ({ seat_no: n, name: `Passenger ${userId}-${n}` })),
  }, { key: uuidv4(), headers, tags }));
  check(p, { 'pay 200, 402 or 410': (r) => [200, 402, 410].includes(r.status) });
  if (p.status === 200) {
    m.paysOk.add(1, tags);
    const pd = decode('pay', p);
    check(pd, { 'ticketed': (x) => x.status === 'TICKETED' && x.tickets.length === seats.length });
    // один виклик console.log на все замовлення: кінець gracefulStop перериває ітерацію між викликами,
    // і в лозі лишалась частина квитків замовлення (S11, 6 "відсутніх" квитків у прогоні M2)
    if (pd.tickets.length) console.log(pd.tickets.map((t) => `TICKET ${trip.id} ${t.ticket_id} ${orderId}`).join('\n'));
    m.tickets.add(pd.tickets.length, tags);
  } else if (p.status === 402 || p.status === 410) {
    (p.status === 402 ? m.paysFailed : m.paysExpired).add(1, tags);
    console.log(`PAY_END ${trip.id} ${orderId} status=${p.status}`);
  } else {
    m.paysUnknown.add(1, tags);
    console.log(`PAY_UNKNOWN ${trip.id} ${orderId} status=${p.status}`);
  }
}

// Тривалість k6 ("2m", "90s", "1m30s") у секундах
export function seconds(d) {
  let s = 0;
  for (const [, n, u] of String(d).matchAll(/(\d+(?:\.\d+)?)(ms|s|m|h)/g)) {
    s += parseFloat(n) * { ms: 0.001, s: 1, m: 60, h: 3600 }[u];
  }
  return s;
}
