// Спільне для сторінок UI (S14a): DOM-помічники, HTTP з X-Served-DC і часом, станції, користувач і токен допуску.
// Усі запити в той nginx, з якого відкрито сторінку (infra/nginx/nginx.conf.template).
"use strict";

const $ = (s, root = document) => root.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k);
  return e;
};

// crypto.randomUUID є лише в secure context (https або localhost); сторінку відкривають і за http://100.x
function uuid() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

const WHY = {
  0: "DC не відповів (мережа або таймаут)",
  401: "немає або прострочений токен допуску: спершу черга",
  402: "оплата не пройшла (Payment Mock), місця звільнено",
  404: "не знайдено",
  409: "хоча б одне місце вже зайняте, бронювання нічого не захопило (all-or-nothing)",
  410: "бронювання прострочене, місця повернулися в продаж",
  422: "Idempotency-Key уже використаний з іншим тілом",
  429: "забагато запитів, повторіть за секунду",
  503: "шард або DC недоступний (можливо, йде failover), повторіть пізніше",
};

const hooks = { log: null, served: null };   // сторінка підставляє свій журнал запитів

async function call(method, path, { body, headers = {}, quiet = false, timeoutMs = 35000 } = {}) {
  const t0 = performance.now();
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  let data = null, status = 0, dc = "";
  try {
    const res = await fetch(path, {
      method, signal: ctl.signal,
      headers: { Accept: "application/json", ...(body ? { "Content-Type": "application/json" } : {}), ...headers },
      body: body ? JSON.stringify(body) : undefined,
    });
    status = res.status;
    dc = res.headers.get("X-Served-DC") || "";
    const text = await res.text();
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  } catch (e) {
    data = { message: String(e.name === "AbortError" ? "timeout" : e.message) };
  } finally {
    clearTimeout(timer);
  }
  const ms = Math.round(performance.now() - t0);
  const r = { ok: status >= 200 && status < 300, status, data, dc, ms, method, path };
  if (!quiet && hooks.log) hooks.log(r);
  if (!quiet && hooks.served) hooks.served(r);
  return r;
}

const explain = (r) => WHY[r.status] || r.data?.message || `код ${r.status}`;

// as_of з Mongo може бути без поясу (naive UTC): без суфікса браузер прочитав би його як місцевий час
const parseUtc = (s) => Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z");
const fmtTime = (iso) => iso ? new Date(iso).toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit" }) : "";
const fmtDate = (iso) => iso ? new Date(iso).toLocaleDateString("uk-UA", { day: "numeric", month: "long" }) : "";
const fmtDur = (a, b) => { const m = Math.round((Date.parse(b) - Date.parse(a)) / 60000); return `${Math.floor(m / 60)} год ${m % 60} хв`; };
const uah = (n) => `${Math.round(n).toLocaleString("uk-UA")} ₴`;
const CLASS_NAME = { "СВ": "Люкс (СВ)", "К": "Купе", "П": "Плацкарт" };
const CLASS_ORDER = ["П", "К", "СВ"];

// ---------------------------------------------------------------- конфіг і станції
async function loadConfig() {
  const r = await call("GET", "/ui/config.json", { quiet: true });
  const self = r.data?.dc || "dc-a";
  return { self, dcs: (r.data?.dcs || self).split(",").filter(Boolean), ctl: !!r.data?.ctl };
}

const STATIONS = { list: [], name: new Map(), code: new Map() };
async function loadStations() {
  try {
    STATIONS.list = await (await fetch("/ui/stations.json")).json();   // [code, name, main], головні першими
    for (const [code, name] of STATIONS.list) {
      STATIONS.name.set(code, name);
      if (!STATIONS.code.has(name.toLowerCase())) STATIONS.code.set(name.toLowerCase(), code);
    }
  } catch { /* без підказок пошук працює за кодом */ }
}
const stationName = (code) => STATIONS.name.get(code) || code;

// ---------------------------------------------------------------- користувач і токен допуску
// Реєстрації немає: user_id з seed (1..100 000), зберігається в браузері.
const SALE_ID = "open-sale-1";
function userId() {
  let u = +localStorage.getItem("uz.user");
  if (!u) { u = 1 + Math.floor(Math.random() * 100000); localStorage.setItem("uz.user", u); }
  return u;
}
function setUserId(u) { localStorage.setItem("uz.user", u); }

function savedToken() {
  try {
    const t = JSON.parse(localStorage.getItem(`uz.token.${userId()}`) || "null");
    return t && t.exp - Date.now() > 30000 ? t.token : null;
  } catch { return null; }
}

// Черга допуску: join, далі status, поки не допустять. onPos показує позицію.
async function ensureToken(onPos = () => {}) {
  const have = savedToken();
  if (have) return have;
  const q = { sale_id: SALE_ID, user_id: userId() };
  let r = await call("POST", "/api/queue/join", { body: q });
  while (r.ok && !r.data.admitted) {
    onPos(r.data.position);
    await new Promise((ok) => setTimeout(ok, Math.min(r.data.poll_after_s || 2, 2) * 1000));
    r = await call("GET", `/api/queue/status?${new URLSearchParams(q)}`);
  }
  if (!r.ok || !r.data.token) throw new Error(`черга: ${explain(r)}`);
  localStorage.setItem(`uz.token.${userId()}`, JSON.stringify({ token: r.data.token, exp: r.data.token_expires_at_ms || Date.now() + 600000 }));
  return r.data.token;
}
function dropToken() { localStorage.removeItem(`uz.token.${userId()}`); }

// Замовлення цього браузера (API не має списку замовлень користувача, тож order_id зберігаємо тут)
function myOrders() {
  try { return JSON.parse(localStorage.getItem(`uz.orders.${userId()}`) || "[]"); } catch { return []; }
}
function rememberOrder(o) {
  const list = myOrders().filter((x) => x.order_id !== o.order_id);
  list.unshift(o);
  localStorage.setItem(`uz.orders.${userId()}`, JSON.stringify(list.slice(0, 50)));
}
