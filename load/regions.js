// Користувачі в кількох регіонах (S10, E5): окремий scenario на кожен DC зі списку DCS, кожен іде на свій
// BASE (EDGE_ADDR цього DC з .env, load.yml передає весь .env через env_file). Частка FOREIGN_SHARE ітерацій
// купує рейс, чий шард в іншому DC (hold і оплата йдуть туди через trip-aware routing), решта рейс "свого"
// DC. У DC без primary шардів (coordinator) усі рейси чужі. Відповідність рейс -> DC береться з /routes
// router-а DC генератора (DC_NAME). Затримки видно за тегами region=local|foreign і dc у summary.
// Env: DCS, BASES (необов'язково, "dc-a=http://...,dc-b=..."), RATE (ітерацій/с на кожен DC, 10), DURATION (1m),
//      FOREIGN_SHARE (0), TRIPS_PER_DC (20, без гарячих рейсів), HOT_TRIPS, FORMAT, ADMISSION, SALE_ID, MAX_VUS.
import http from 'k6/http';
import { hotTrips, pick, sample } from './lib/util.js';
import { ADMISSION_ON } from './lib/queue.js';
import { FORMAT } from './lib/api.js';
import { buy, tripInfo, runInfo, runEnd } from './lib/journey.js';

const key = (dc) => dc.toUpperCase().replace(/-/g, '_');
const DCS = (__ENV.DCS || 'dc-a').split(',').filter(Boolean);
const OVERRIDE = Object.fromEntries((__ENV.BASES || '').split(',').filter(Boolean).map((x) => x.split('=')));
const baseOf = (dc) => OVERRIDE[dc] || `http://${__ENV[`${key(dc)}_EDGE_ADDR`]}`;
const RATE = parseInt(__ENV.RATE || '10', 10);
const DURATION = __ENV.DURATION || '1m';
const FOREIGN_SHARE = parseFloat(__ENV.FOREIGN_SHARE || '0');
const TRIPS_PER_DC = parseInt(__ENV.TRIPS_PER_DC || '20', 10);
// Генератор на клієнті (db: false, без router): router першого DC зі списку
const ROUTER = __ENV.ROUTER_ADDR || __ENV[`${key(DCS.includes(__ENV.DC_NAME) ? __ENV.DC_NAME : DCS[0])}_ROUTER_ADDR`];

http.setResponseCallback(http.expectedStatuses(200, 201, 204, 402, 409, 410));

const scenarios = {};
const thresholds = { server_errors: ['count==0'], rate_limited: ['count==0'], checks: ['rate>0.99'] };
for (const dc of DCS) {
  scenarios[`region_${key(dc).toLowerCase()}`] = {
    executor: 'constant-arrival-rate',
    rate: RATE,
    timeUnit: '1s',
    duration: DURATION,
    preAllocatedVUs: Math.min(RATE * 2, 100),
    maxVUs: parseInt(__ENV.MAX_VUS || String(Math.min(RATE * 10, 300)), 10),
    exec: 'region',
    env: { REGION: dc },
    tags: { dc },
  };
  // порожні пороги, щоб k6 показав підметрики hold і pay за регіоном у summary
  for (const r of ['local', 'foreign']) {
    thresholds[`http_req_duration{name:hold,dc:${dc},region:${r}}`] = ['max>=0'];
    thresholds[`http_req_duration{name:pay,dc:${dc},region:${r}}`] = ['max>=0'];
  }
}

export const options = { scenarios, thresholds, summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'] };

export function setup() {
  if (!ROUTER) throw new Error('немає ROUTER_ADDR / DC_<X>_ROUTER_ADDR');
  const r = http.get(`http://${ROUTER}/routes`, { tags: { name: 'setup' } });
  if (r.status !== 200) throw new Error(`router /routes: ${r.status}`);
  const routes = r.json('routes');
  const hot = new Set(hotTrips());
  const byDc = {};
  for (const [t, dc] of Object.entries(routes)) {
    if (hot.has(Number(t))) continue;
    (byDc[dc] = byDc[dc] || []).push(Number(t));
  }
  const base0 = baseOf(DCS[0]);
  const home = {};
  for (const dc of Object.keys(byDc)) home[dc] = sample(byDc[dc], TRIPS_PER_DC).map((id) => tripInfo(base0, id));
  const saleId = __ENV.SALE_ID || `regions-${Date.now()}`;
  const ids = Object.values(home).flat().map((t) => t.id);
  console.log(`FORMAT=${FORMAT} ADMISSION=${ADMISSION_ON ? 'on' : 'off'} FOREIGN_SHARE=${FOREIGN_SHARE} ` +
    `DCS=${DCS.map((d) => `${d}=${baseOf(d)}`).join(',')} home=${Object.keys(home).map((d) => `${d}:${home[d].length}`).join(',')}`);
  runInfo(ids, 'scenario=regions');
  return { home, saleId };
}

export function region(data) {
  const dc = __ENV.REGION;
  const own = data.home[dc] || [];
  const foreign = Object.entries(data.home).filter(([d]) => d !== dc).flatMap(([, ts]) => ts);
  const isForeign = own.length === 0 || (foreign.length > 0 && Math.random() < FOREIGN_SHARE);
  const trip = pick(isForeign ? foreign : own);
  buy(baseOf(dc), trip, {
    saleId: `${data.saleId}-${dc}`,
    admission: ADMISSION_ON,
    // trip: для обробки k6 --out csv (E6: запити рейсів шарда, що відмовив); у пороги summary не входить
    tags: { region: isForeign ? 'foreign' : 'local', trip: String(trip.id) },
  });
}

export function teardown() {
  runEnd();
}
