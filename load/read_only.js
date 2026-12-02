// Лише читання (S10): пошук і схема вагона гарячих рейсів, без черги і бронювань (Search API, Mongo, кеш Redis).
// Env: BASE, HOT_TRIPS, RATE (ітерацій/с, кожна 2 запити, 200), DURATION (1m), RAMP (10s), PRE_VUS, MAX_VUS.
import http from 'k6/http';
import { hotTrips, pick } from './lib/util.js';
import { browse, tripInfo, iterationUser, seconds } from './lib/journey.js';

const BASE = __ENV.BASE || 'http://127.0.0.1:18080';
const RATE = parseInt(__ENV.RATE || '200', 10);
const DURATION = seconds(__ENV.DURATION || '1m');
const RAMP = Math.min(seconds(__ENV.RAMP || '10s'), DURATION);

export const options = {
  scenarios: {
    read_only: {
      executor: 'ramping-arrival-rate',
      startRate: 0,
      timeUnit: '1s',
      preAllocatedVUs: parseInt(__ENV.PRE_VUS || String(Math.min(RATE, 200)), 10),
      maxVUs: parseInt(__ENV.MAX_VUS || String(Math.min(RATE * 3, 600)), 10),
      stages: [
        { target: RATE, duration: `${RAMP}s` },
        { target: RATE, duration: `${DURATION - RAMP}s` },
      ],
    },
  },
  thresholds: {
    server_errors: ['count==0'],
    rate_limited: ['count==0'],
    checks: ['rate>0.99'],
    'http_req_duration{name:search}': ['p(95)<500'],
    'http_req_duration{name:seats}': ['p(95)<500'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  return { trips: hotTrips().map((id) => tripInfo(BASE, id)) };
}

export default function (data) {
  browse(BASE, pick(data.trips), iterationUser().headers);
}
