// Лише hold на гарячий рейс (E3, E4; E2 з FORMAT): без черги (ADMISSION=off на edge), без оплати.
// Ітерація = один POST hold на SEATS випадкових місць вагона. Місця повертаються самі: Booking API з малим
// HOLD_TTL_S (2 с) забирає прострочені hold у наступному book_hold, тож рейс не розпродується.
// Кожен 201: рядок HOLD у --console-output для tools/hold_dups.py.
// WAGON: номер гарячого вагона (максимальна конкуренція) або all (рівномірно по вагонах рейсу).
// Env: BASE, TRIP (129), WAGON (all), SEATS (1), RATE (200 ітерацій/с), DURATION (2m), RAMP (0: constant-arrival-rate;
//      інакше ramping від 0 до RATE за DURATION, пошук насичення), MAX_VUS (400), FORMAT.
import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';
import exec from 'k6/execution';
import { uuidv4 } from './lib/util.js';
import { postIdem as post, decode, FORMAT } from './lib/api.js';
import { tripInfo } from './lib/journey.js';

const BASE = __ENV.BASE || 'http://127.0.0.1:18080';
const TRIP = parseInt(__ENV.TRIP || '129', 10);
const WAGON = __ENV.WAGON || 'all';
const SEATS = parseInt(__ENV.SEATS || '1', 10);
const RATE = parseInt(__ENV.RATE || '200', 10);
const DURATION = __ENV.DURATION || '2m';
const RAMP = (__ENV.RAMP || '0') !== '0';
const MAX_VUS = parseInt(__ENV.MAX_VUS || '400', 10);

const created = new Counter('holds_created');
const conflict = new Counter('holds_conflict');
const serverErrors = new Counter('server_errors');
// E2: розмір тіл hold у байтах (без заголовків HTTP)
const reqBytes = new Trend('hold_req_body_bytes');
const respBytes = new Trend('hold_resp_body_bytes');
const size = (b) => (b == null ? 0 : (typeof b === 'string' ? b.length : b.byteLength));

http.setResponseCallback(http.expectedStatuses(201, 409));

const scenario = RAMP
  ? { executor: 'ramping-arrival-rate', startRate: 0, timeUnit: '1s', preAllocatedVUs: 50, maxVUs: MAX_VUS,
      stages: [{ target: RATE, duration: DURATION }] }
  : { executor: 'constant-arrival-rate', rate: RATE, timeUnit: '1s', duration: DURATION, preAllocatedVUs: 50,
      maxVUs: MAX_VUS };

export const options = {
  scenarios: { hold: scenario },
  thresholds: { server_errors: ['count==0'], 'http_req_duration{name:hold}': ['max>=0'] },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  const t = tripInfo(BASE, TRIP);
  const wagons = WAGON === 'all' ? t.wagons : [parseInt(WAGON, 10)];
  const seats = {};
  for (const w of wagons) {
    const r = http.get(`${BASE}/api/trips/${TRIP}/wagons/${w}/seats`, { tags: { name: 'setup' } });
    seats[w] = r.json('seats').map((x) => x.no);
  }
  console.log(`hold.js FORMAT=${FORMAT} TRIP=${TRIP} WAGON=${WAGON} wagons=${wagons.length} SEATS=${SEATS} RATE=${RATE} RAMP=${RAMP}`);
  return { wagons, seats };
}

export default function (data) {
  const w = data.wagons[Math.floor(Math.random() * data.wagons.length)];
  const all = data.seats[w];
  const pickSet = new Set();
  while (pickSet.size < Math.min(SEATS, all.length)) pickSet.add(all[Math.floor(Math.random() * all.length)]);
  const seats = [...pickSet].sort((a, b) => a - b);
  const n = exec.scenario.iterationInTest;
  const t0 = Date.now();
  const r = post(`${BASE}/api/booking/trips/${TRIP}/holds`, 'hold',
    { trip_id: TRIP, wagon_no: w, seats, user_id: 1 + ((n * 7919) % 100000) },
    { key: uuidv4(), headers: { 'X-Forwarded-For': `10.${200 + (n >> 16) % 50}.${(n >> 8) & 255}.${n & 255}` } });
  const t1 = Date.now();
  if (r.status === 201) {
    created.add(1);
    reqBytes.add(size(r.request.body));
    respBytes.add(size(r.body));
    // звірка дублів (tools/hold_dups.py): два hold на те саме місце з перекриттям [створено, expires_at)
    const h = decode('hold', r);
    console.log(`HOLD ${TRIP} ${w} ${seats.join('-')} ${h.hold_id} ${h.expires_at_ms} ${t0} ${t1}`);
  }
  else if (r.status === 409) conflict.add(1);
  else if (r.status >= 500 || r.status === 0) serverErrors.add(1);
  check(r, { 'hold 201 or 409': (x) => x.status === 201 || x.status === 409 });
}
