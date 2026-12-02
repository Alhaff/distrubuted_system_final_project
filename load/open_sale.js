// Відкриття продажу (S10, E1): ramping-arrival-rate нових користувачів на гарячі рейси через nginx BASE.
// Ітерація = один користувач: черга (join, опитування status), пошук, схема вагона, hold з ретраями на 409
// на інші місця (HOLD_ATTEMPTS), оплата (load/lib/journey.js). Hold і оплата рейсу з шардом в іншому DC
// ідуть туди через trip-aware routing nginx.
// Env: HOT_TRIPS, RATE (ітерацій/с на плато, 200), DURATION (усього, 2m), RAMP (розгін, 15s), FORMAT, ADMISSION,
//      SALE_ID, PRE_VUS, MAX_VUS (обмежені: користувачі в черзі тримають VU), QUEUE_MAX_WAIT_S (60), HOLD_ATTEMPTS (3).
// Квитки: k6 --console-output=/results/open_sale/k6.log, звірка: invariant_checker.py --k6-log.
// dropped_iterations > 0 означає, що всі MAX_VUS зайняті (черга росте швидше, ніж ADMIT_RATE її пропускає).
import { hotTrips } from './lib/util.js';
import { ADMISSION_ON } from './lib/queue.js';
import { FORMAT } from './lib/api.js';
import { buy, tripInfo, runInfo, runEnd, seconds } from './lib/journey.js';
import { pick } from './lib/util.js';
import http from 'k6/http';

const BASE = __ENV.BASE || 'http://127.0.0.1:18080';
const RATE = parseInt(__ENV.RATE || '200', 10);
const DURATION = seconds(__ENV.DURATION || '2m');
const RAMP = Math.min(seconds(__ENV.RAMP || '15s'), DURATION);
const PRE_VUS = parseInt(__ENV.PRE_VUS || String(Math.min(RATE * 2, 400)), 10);
const MAX_VUS = parseInt(__ENV.MAX_VUS || String(Math.min(RATE * 5, 1000)), 10);

http.setResponseCallback(http.expectedStatuses(200, 201, 204, 402, 409, 410));

export const options = {
  scenarios: {
    open_sale: {
      executor: 'ramping-arrival-rate',
      startRate: 0,
      timeUnit: '1s',
      preAllocatedVUs: PRE_VUS,
      maxVUs: MAX_VUS,
      stages: [
        { target: RATE, duration: `${RAMP}s` },
        { target: RATE, duration: `${DURATION - RAMP}s` },
      ],
      gracefulStop: '30s',
    },
  },
  thresholds: {
    server_errors: ['count==0'],
    rate_limited: ['count==0'],
    checks: ['rate>0.99'],
    'http_req_duration{name:hold}': ['p(95)<2000'],
    'http_req_duration{name:pay}': ['p(95)<5000'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  const trips = hotTrips().map((id) => tripInfo(BASE, id));
  const saleId = __ENV.SALE_ID || `open-sale-${Date.now()}`;
  console.log(`FORMAT=${FORMAT} ADMISSION=${ADMISSION_ON ? 'on' : 'off'} sale_id=${saleId} RATE=${RATE} VUs ${PRE_VUS}..${MAX_VUS}`);
  runInfo(trips.map((t) => t.id), `scenario=open_sale base=${BASE}`);
  return { trips, saleId };
}

export default function (data) {
  buy(BASE, pick(data.trips), { saleId: data.saleId, admission: ADMISSION_ON });
}

export function teardown() {
  runEnd();
}
