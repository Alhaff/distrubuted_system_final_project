// Перевірка limit_req: RATE (за замовчуванням 200) запитів/с з однієї IP на /api/search протягом DURATION.
// Очікування: частина відповідей 429 RATE_LIMITED (zone perip: 50 r/s, burst 100), жодного 5xx.
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const BASE = __ENV.BASE || 'http://127.0.0.1:18080';
const limited = new Counter('rate_limited');
const passed = new Counter('passed');
const serverErrors = new Counter('server_errors');

http.setResponseCallback(http.expectedStatuses(200, 429));

export const options = {
  scenarios: {
    burst: {
      executor: 'constant-arrival-rate',
      rate: parseInt(__ENV.RATE || '200', 10),
      timeUnit: '1s',
      duration: __ENV.DURATION || '5s',
      preAllocatedVUs: 50,
      maxVUs: 400,
    },
  },
  thresholds: { rate_limited: ['count>0'], server_errors: ['count==0'] },
};

export default function () {
  const r = http.get(`${BASE}/api/search?from=KYIV&to=LVIV&date=2027-01-01`);
  if (r.status === 429) {
    limited.add(1);
    check(r, {
      'body RATE_LIMITED': (x) => x.json('code') === 'RATE_LIMITED',
      'Retry-After': (x) => x.headers['Retry-After'] === '1',
    });
  } else if (r.status === 200) passed.add(1);
  else if (r.status >= 500 || r.status === 0) serverErrors.add(1);
}
