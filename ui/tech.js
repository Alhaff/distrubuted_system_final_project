// Панель "Під капотом" (S14a): що відбувається в розподіленій системі під час покупки.
// Стан DC (/healthz через /dc/<name>/), сховища з Prometheus (/prom/), журнал запитів з X-Served-DC,
// узгодженість схеми вагона між DC (Search API кожного DC, eventual). Помічники в common.js.
"use strict";

const TECH = {
  on: localStorage.getItem("uz.tech") === "1",
  self: "", dcs: [],
  focus: null,          // {trip, wagon}: вагон, який порівнюємо між DC
  cols: {},             // dc -> {ok, ms, err, asOf, seats: Map(no -> status), at}
  diff: new Set(),      // номери місць фокус-вагона, де свіжі DC розходяться
  onDiff: null,         // book.js перемальовує схему, коли diff змінився
  log: [],
  health: {},           // dc -> відповідь /healthz
  // Демо-кнопки "відрізати DC" (tools/demo_ctl.py, лише коли сторінку відкрито через вхід на ноутбуці)
  ctl: { on: false, dcs: {}, cuttable: [], job: null, seen: 0 },
};

const dcBase = (dc) => (dc === TECH.self ? "" : `/dc/${dc}`);

function techToggle(on = !TECH.on) {
  TECH.on = on;
  localStorage.setItem("uz.tech", on ? "1" : "0");
  $("#tech").hidden = !on;
  document.body.classList.toggle("tech-on", on);
  $("#tech-toggle").classList.toggle("on", on);
  if (on) { pollHealth(); pollProm(); renderLog(); pollConsistency(); }
  else { TECH.diff = new Set(); TECH.onDiff?.(); }
}

// ---------------------------------------------------------------- журнал запитів
function techLog(r) {
  TECH.log.unshift(r);
  TECH.log.length = Math.min(TECH.log.length, 40);
  if (TECH.on) renderLog();
}

// Рядок без HTTP-запиту: кроки саги бронювання й оплати (book.js)
function techNote(text) {
  TECH.log.unshift({ note: text });
  TECH.log.length = Math.min(TECH.log.length, 40);
  if (TECH.on) renderLog();
}

function renderLog() {
  $("#t-log").replaceChildren(...TECH.log.map((r) => r.note ? el("li", { class: "note" }, r.note) : el("li", {},
    el("span", { class: `code c${String(r.status)[0]}` }, String(r.status || "ERR")), " ",
    el("span", { class: "path" }, `${r.method} ${r.path.split("?")[0].replace(/[0-9a-f]{8}-[0-9a-f-]{27}/g, "…")}`), " ",
    el("b", { class: "dc" }, r.dc || "?"), ` ${r.ms} мс`,
    r.status >= 400 || r.status === 0 ? el("div", { class: "why" }, explain(r)) : null)));
}

// ---------------------------------------------------------------- стан DC і сховищ
async function pollHealth() {
  if (!TECH.on) return;
  await Promise.all(TECH.dcs.map(async (dc) => {
    TECH.health[dc] = await call("GET", `${dcBase(dc)}/healthz`, { quiet: true, timeoutMs: 3000 });
  }));
  renderDcs();
}

function renderDcs() {
  const C = TECH.ctl, busy = C.job?.running;
  const rows = TECH.dcs.map((dc) => {
    const r = TECH.health[dc] || {}, cut = C.dcs[dc] === "cut";
    let btn = null;
    if (C.on && C.cuttable.includes(dc)) {
      btn = el("button", { class: "secondary ctl", disabled: busy || null,
        title: cut ? "повернути мережу, rejoin бази, primary шарда назад" : "розділ мережі як в E7, потім failover шарда",
        onclick: () => ctlRun(cut ? "heal" : "cut", dc) }, cut ? "повернути" : "відрізати");
    } else if (C.on) {
      btn = el("small", { class: "muted ctl", title: "тут coordinator Citus, автоматичного failover coordinator-а немає" }, "coordinator");
    }
    return el("div", { class: "dcrow" + (cut ? " cut" : "") }, el("i", { class: "dot " + (r.ok ? "up" : "down") }),
      el("b", {}, dc), dc === TECH.self ? el("small", { class: "muted" }, " вхід") : null,
      cut ? el("small", { class: "badge-cut" }, "відрізано") : null,
      el("span", { class: "muted" }, r.ok ? `${r.ms} мс` : r.status ? `код ${r.status}` : r.ms ? "немає відповіді" : ""), btn);
  });
  const head = TECH.dcs.includes(TECH.self) ? [] :
    [el("p", { class: "muted small" }, "Вхід: проксі на ноутбуці, запит іде в перший живий DC (замість GeoDNS)")];
  const job = C.job ? el("p", { class: "ctl-job" + (C.job.rc ? " fail" : "") },
    `${C.job.cmd === "cut" ? "Відрізання" : "Повернення"} ${C.job.dc}: `,
    C.job.running ? `триває, ${Math.round(Date.now() / 1000 - C.job.started)} с` : C.job.rc ? "помилка" : "",
    C.job.steps.length ? el("small", { class: "muted" }, `${C.job.running ? " · " : ""}${C.job.steps.at(-1).text}`) : null) : null;
  $("#t-dcs").replaceChildren(...head, ...rows, job);
}

// ---------------------------------------------------------------- демо: відрізати DC
async function pollCtl() {
  if (!TECH.on || !TECH.ctl.on) return;
  const r = await call("GET", "/ctl/state", { quiet: true, timeoutMs: 5000 });
  if (!r.ok) return;
  const C = TECH.ctl, key = (j) => j && `${j.cmd}/${j.dc}/${j.started}`;
  // нова дія: її кроки в журнал з початку; дія, що завершилась до відкриття сторінки, у журнал не йде
  if (key(r.data.job) !== key(C.job)) C.seen = C.job === null && r.data.job && !r.data.job.running ? r.data.job.steps.length : 0;
  Object.assign(C, { dcs: r.data.dcs, cuttable: r.data.cuttable, job: r.data.job });
  for (const st of (C.job?.steps || []).slice(C.seen)) techNote(`[${C.job.dc} +${Math.round(st.t)} с] ${st.text}`);
  C.seen = C.job?.steps.length || 0;
  renderDcs();
}

async function ctlRun(cmd, dc) {
  const what = cmd === "cut"
    ? `Відрізати ${dc} від мережі? Його primary шарда перейде в інший DC (близько 1 хв).`
    : `Повернути ${dc}? Rejoin бази і повернення primary шарда, 1-3 хв.`;
  if (!confirm(what)) return;
  const r = await call("POST", `/ctl/${cmd}/${dc}`, { headers: { "X-Demo-Ctl": "1" }, quiet: true });
  if (!r.ok) techNote(`демо: ${r.data?.message || "код " + r.status}`);
  pollCtl();
}

async function prom(q) {
  const r = await call("GET", `/prom/api/v1/query?${new URLSearchParams({ query: q })}`, { quiet: true, timeoutMs: 3000 });
  if (!r.ok || r.data?.status !== "success") throw new Error(r.status ? `код ${r.status}` : "немає відповіді");
  return r.data.data.result;
}

async function pollProm() {
  if (!TECH.on) return;
  const box = $("#t-prom");
  try {
    const [mongo, replica, up, lag] = await Promise.all([
      prom("mongodb_myState"), prom("pg_replication_is_replica"), prom("pg_up"),
      prom("histogram_quantile(0.95, sum by (dc, le) (rate(projector_lag_seconds_bucket[1m])))"),
    ]);
    const rows = [];
    const prim = mongo.filter((m) => m.value[1] === "1").map((m) => m.metric.dc);
    rows.push(["MongoDB rs0, primary", prim.join(", ") || "немає"]);
    // primary групи PG: живий і не репліка (після failover це колишній standby)
    const isUp = new Map(up.map((m) => [m.metric.instance, m.value[1] === "1"]));
    const groups = {};
    for (const m of replica) {
      const g = (m.metric.pg_role || "").replace(/-(primary|standby)$/, "");
      if (!g) continue;
      groups[g] ??= [];
      if (m.value[1] === "0" && isUp.get(m.metric.instance) !== false) groups[g].push(m.metric.dc);
    }
    for (const g of Object.keys(groups).sort())
      rows.push([g === "coord" ? "Citus coordinator" : `PostgreSQL ${g}, primary`, groups[g].join(" і ") || "немає"]);
    const lags = lag.filter((m) => m.value[1] !== "NaN").map((m) => `${m.metric.dc} ${(+m.value[1] * 1000).toFixed(0)} мс`);
    rows.push(["Лаг проєкції p95, 1 хв", lags.join(", ") || "подій не було"]);
    box.replaceChildren(el("table", {}, ...rows.map(([k, v]) => el("tr", {}, el("td", { class: "muted" }, k), el("td", {}, v)))));
  } catch (e) {
    box.replaceChildren(el("p", { class: "muted" }, `Prometheus недоступний (${e.message}), видно лише /healthz`));
  }
}

// ---------------------------------------------------------------- узгодженість вагона між DC
function techFocus(trip, wagon) {
  if (TECH.focus?.trip === trip && TECH.focus?.wagon === wagon) return;
  TECH.focus = trip ? { trip, wagon } : null;
  TECH.cols = {}; TECH.diff = new Set();
  if (TECH.on) { renderConsistency(); pollConsistency(); }
}

async function pollConsistency() {
  if (!TECH.on || !TECH.focus || TECH.busy) return;
  TECH.busy = true;
  const { trip, wagon } = TECH.focus;
  const res = await Promise.all(TECH.dcs.map((dc) =>
    call("GET", `${dcBase(dc)}/api/trips/${trip}/wagons/${wagon}/seats`, { quiet: true, timeoutMs: 3000 })));
  TECH.busy = false;
  if (TECH.focus?.trip !== trip || TECH.focus?.wagon !== wagon) return;
  TECH.dcs.forEach((dc, i) => {
    const r = res[i];
    const c = TECH.cols[dc] ??= {};
    c.ms = r.ms;
    if (r.ok && r.data?.seats) {
      Object.assign(c, { ok: true, err: "", at: Date.now(), asOf: r.data.as_of ? parseUtc(r.data.as_of) : null,
        seats: new Map(r.data.seats.map((s) => [s.no, s.status])) });
    } else {
      Object.assign(c, { ok: false, err: r.status ? `код ${r.status}` : "немає відповіді" });
    }
  });
  const fresh = Object.values(TECH.cols).filter((c) => c.ok && Date.now() - c.at < 3000);
  const diff = new Set();
  for (const n of fresh[0]?.seats.keys() || [])
    if (new Set(fresh.map((c) => c.seats.get(n))).size > 1) diff.add(n);
  const changed = diff.size !== TECH.diff.size || [...diff].some((n) => !TECH.diff.has(n));
  TECH.diff = diff;
  renderConsistency();
  if (changed) TECH.onDiff?.();
}

function renderConsistency() {
  const box = $("#t-cons");
  if (!TECH.focus) { box.replaceChildren(el("p", { class: "muted" }, "Відкрийте вагон, щоб порівняти його схему в різних DC.")); return; }
  const { wagon } = TECH.focus;
  box.replaceChildren(
    el("p", { class: "muted" }, `Вагон ${wagon}: кожен DC читає схему зі своєї копії (MongoDB, проєкція подій). `,
      TECH.diff.size ? el("b", { class: "err" }, `Розходяться місця: ${[...TECH.diff].sort((a, b) => a - b).join(", ")}`) : "Зараз копії збігаються."),
    el("table", { class: "cons" },
      el("tr", {}, el("th", {}, "DC"), el("th", {}, "зайнято"), el("th", {}, "відповідь"), el("th", {}, "остання подія")),
      ...TECH.dcs.map((dc) => {
        const c = TECH.cols[dc];
        if (!c) return el("tr", {}, el("td", {}, dc), el("td", { colspan: 3, class: "muted" }, "..."));
        if (!c.ok) return el("tr", { class: "down" }, el("td", {}, dc), el("td", { colspan: 3, class: "err" }, c.err));
        const busy = [...c.seats.values()].filter((s) => s !== "FREE").length;
        const age = c.asOf ? `${((Date.now() - c.asOf) / 1000).toFixed(0)} с тому` : "не було";
        return el("tr", {}, el("td", {}, dc), el("td", {}, String(busy)), el("td", {}, `${c.ms} мс`), el("td", {}, age));
      })));
}

async function techInit(cfg) {
  TECH.self = cfg.self; TECH.dcs = cfg.dcs; TECH.ctl.on = cfg.ctl;
  hooks.log = techLog;
  $("#tech-toggle").addEventListener("click", () => techToggle());
  techToggle(TECH.on);
  setInterval(pollHealth, 3000);
  setInterval(pollProm, 5000);
  setInterval(pollConsistency, 1000);
  if (cfg.ctl) { pollCtl(); setInterval(pollCtl, 2000); }
}
