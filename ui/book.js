// Пасажирська сторінка (S14a): напрямок, потяг, вагон і місця, пасажири, оплата; "Мої квитки".
// Демо розподіленої системи в тій самій сторінці: панель "Під капотом" (tech.js).
// Лише наявні ендпоінти /api/ (contracts/openapi.yaml). Помічники в common.js.
"use strict";

const B = {
  trips: [],            // результати пошуку: TripSummary + details (wagons)
  trip: null,           // вибраний рейс (TripDetails)
  cls: null,            // вибраний клас вагона
  seats: {},            // wagon_no -> [{no, berth, compartment, price_uah, status}]
  sel: new Map(),        // wagon_no -> [місця]; до 4 сумарно, у будь-яких вагонах
  group: null,          // поточне бронювання: {id, done, orders: [як у myOrders]}, одне замовлення на вагон
  timer: null,
};

// ---------------------------------------------------------------- автодоповнення станцій
function attachAutocomplete(input) {
  const list = input.parentElement.querySelector(".ac-list");
  let items = [], idx = -1, typed = false;
  const show = () => {
    const q = typed ? input.value.trim().toLowerCase() : "";
    items = q ? STATIONS.list.filter(([c, n]) => n.toLowerCase().includes(q) || c.toLowerCase().startsWith(q))
      : STATIONS.list.filter((s) => s[2]);
    // збіг з початку назви вище, головні станції вище; без введення порядок файлу (головні за значущістю)
    if (q) items.sort((a, b) => (!a[1].toLowerCase().startsWith(q)) - (!b[1].toLowerCase().startsWith(q)) || b[2] - a[2]);
    items = items.slice(0, q ? 10 : 50);
    idx = -1;
    list.replaceChildren(...items.map(([code, name], i) =>
      el("li", { onmousedown: (e) => { e.preventDefault(); pick(i); } }, name, el("small", {}, code))));
    list.hidden = !items.length;
  };
  const pick = (i) => {
    const [code, name] = items[i];
    input.value = name; input.dataset.code = code; list.hidden = true; typed = false;
  };
  // фокус відкриває список головних станцій (як select), введення фільтрує всі 1 687
  input.addEventListener("input", () => { delete input.dataset.code; typed = true; show(); });
  input.addEventListener("focus", () => { typed = false; input.select(); show(); });
  input.addEventListener("click", () => { if (list.hidden) { typed = false; show(); } });
  input.addEventListener("blur", () => setTimeout(() => (list.hidden = true), 100));
  input.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      idx = (idx + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      [...list.children].forEach((li, i) => li.classList.toggle("on", i === idx));
      e.preventDefault();
    } else if (e.key === "Enter" && idx >= 0) { pick(idx); e.preventDefault(); }
  });
}

function codeOf(input) {
  if (input.dataset.code) return input.dataset.code;
  const v = input.value.trim();
  return STATIONS.code.get(v.toLowerCase()) || v.toUpperCase();
}

function setStation(input, code) { input.value = stationName(code); input.dataset.code = code; }

// ---------------------------------------------------------------- кроки
function step(name) {
  const order = ["train", "seats", "pass", "pay"];
  const at = order.indexOf(name);
  document.querySelectorAll("#steps li").forEach((li) => {
    const i = order.indexOf(li.dataset.step);
    li.className = i < at ? "done" : i === at ? "on" : "";
  });
}

// ---------------------------------------------------------------- пошук і список потягів
// ---------------------------------------------------------------- дати
const isoDay = (d) => d.toISOString().slice(0, 10);
function addDays(date, k) { const d = new Date(date + "T12:00:00"); d.setDate(d.getDate() + k); return isoDay(d); }
const freeOf = (t) => Object.values(t.free_by_class || {}).reduce((a, b) => a + b, 0);
const SEARCH_DAYS = 30;   // рейси є на 30 днів від дати seed (contracts/dataset.md)

async function searchDay(from, to, date, quiet = false) {
  const r = await call("GET", `/api/search?${new URLSearchParams({ from, to, date })}`, { quiet });
  return { ...r, trips: r.ok ? r.data.trips || [] : [] };
}

// Найближча дата після date, на яку є потяг з вільними місцями: по 6 днів паралельно, до SEARCH_DAYS
async function nearestDate(from, to, date) {
  for (let k = 1; k <= SEARCH_DAYS; k += 6) {
    const days = [...Array(6)].map((_, i) => addDays(date, k + i));
    const res = await Promise.all(days.map((d) => searchDay(from, to, d, true)));
    const i = res.findIndex((r) => r.trips.some((t) => freeOf(t) > 0));
    if (i >= 0) return { date: days[i], trips: res[i].trips };
  }
  return null;
}

// exact: показати саме цю дату (клік по дню на смужці); інакше, якщо квитків немає, перейти на найближчу
async function search(ev, { exact = false } = {}) {
  ev?.preventDefault();
  const from = codeOf($("#from")), to = codeOf($("#to"));
  let date = $("#date").value;
  if (!from || !to || !date) return;
  closeSeats();
  step("train");
  const box = $("#trains");
  box.replaceChildren(el("p", { class: "muted" }, "Шукаємо потяги..."));
  const r = await searchDay(from, to, date);
  if (!r.ok) { box.replaceChildren(el("p", { class: "err" }, `Пошук не вдався: ${explain(r)}`)); return; }
  let trips = r.trips, notice = null;
  if (!trips.some((t) => freeOf(t) > 0)) {
    box.replaceChildren(el("p", { class: "muted" }, `На ${fmtDate(date)} квитків немає, шукаємо найближчу дату...`));
    const near = await nearestDate(from, to, date);
    if (!near) {
      renderDays(date, from, to);
      box.replaceChildren(el("div", { class: "card empty" },
        el("b", {}, `${stationName(from)} - ${stationName(to)}: квитків немає на ${SEARCH_DAYS} днів уперед`),
        el("p", { class: "muted" }, "Пошук іде лише за кінцевими станціями маршруту. Спробуйте інший напрямок або популярні нижче.")));
      history.replaceState(null, "", `#/?from=${from}&to=${to}&date=${date}`);
      return;
    }
    if (exact) {
      notice = el("div", { class: "card notice" }, `На ${fmtDate(date)} квитків немає. Найближчі: `,
        el("button", { class: "link", onclick: () => { $("#date").value = near.date; search(); } }, fmtDate(near.date)));
      trips = [];
    } else {
      notice = el("div", { class: "card notice" }, `На ${fmtDate(date)} квитків немає, показано найближчу дату з квитками: `, el("b", {}, fmtDate(near.date)));
      date = near.date; $("#date").value = date; trips = near.trips;
    }
  }
  history.replaceState(null, "", `#/?from=${from}&to=${to}&date=${date}`);
  renderDays(date, from, to);
  if (!trips.length) { box.replaceChildren(notice); return; }
  // ціни класів є лише в деталях рейсу; рейсів на дату мало, тож читаємо деталі кожного
  const details = await Promise.all(trips.map((t) => call("GET", `/api/trips/${t.trip_id}`, { quiet: true })));
  B.trips = trips.map((t, i) => ({ ...t, wagons: details[i].ok ? details[i].data.wagons : [] }));
  await Promise.all(B.trips.map(loadPrices));
  box.replaceChildren(notice || "", el("p", { class: "muted count" }, `${B.trips.length} ${plural(B.trips.length, "потяг", "потяги", "потягів")}`),
    ...B.trips.map(trainCard));
}

// Ціна є лише в схемі місць (WagonSeats.price_uah): читаємо перший вагон кожного класу
const PRICES = {};   // trip_id -> {клас: грн}
async function loadPrices(t) {
  if (PRICES[t.trip_id]) return;
  const first = {};
  for (const w of t.wagons || []) first[w.type] ??= w.no;
  const out = {};
  await Promise.all(Object.entries(first).map(async ([cls, no]) => {
    const r = await call("GET", `/api/trips/${t.trip_id}/wagons/${no}/seats`, { quiet: true });
    if (r.ok && r.data.seats?.length) out[cls] = r.data.seats[0].price_uah;
  }));
  PRICES[t.trip_id] = out;
}

const plural = (n, one, few, many) => (n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? few : many);

function classesOf(t) {
  const by = {};
  for (const w of t.wagons || []) {
    by[w.type] ??= { free: 0, price: Infinity, wagons: 0 };
    by[w.type].free += w.free; by[w.type].wagons += 1;
    by[w.type].price = PRICES[t.trip_id]?.[w.type] ?? Infinity;
  }
  // free_by_class з пошуку (проєкція), ціна з деталей рейсу
  for (const [k, v] of Object.entries(t.free_by_class || {})) { by[k] ??= { price: Infinity }; by[k].free = v; }
  return CLASS_ORDER.filter((c) => by[c]).map((c) => ({ cls: c, ...by[c] }));
}

function trainCard(t) {
  return el("article", { class: "card train" },
    el("div", { class: "train-main" },
      el("span", { class: "badge" }, t.train_no),
      el("div", { class: "times" },
        el("div", {}, el("b", { class: "t" }, fmtTime(t.departure)), el("div", { class: "muted" }, fmtDate(t.departure)), el("div", {}, stationName(t.from))),
        el("div", { class: "dur" }, el("span", {}, fmtDur(t.departure, t.arrival))),
        el("div", {}, el("b", { class: "t" }, fmtTime(t.arrival)), el("div", { class: "muted" }, fmtDate(t.arrival)), el("div", {}, stationName(t.to))))),
    el("div", { class: "classes" }, ...classesOf(t).map((c) =>
      el("button", { class: "cls", disabled: !c.free, onclick: () => openTrip(t.trip_id, c.cls) },
        el("span", {}, CLASS_NAME[c.cls]),
        el("small", { class: "muted" }, `${c.free} ${plural(c.free, "місце", "місця", "місць")}`),
        el("b", {}, Number.isFinite(c.price) ? uah(c.price) : "")))));
}

function renderDays(date, from, to) {
  const box = $("#days");
  const days = [-2, -1, 0, 1, 2].map((k) => addDays(date, k));
  const go = (d) => { $("#date").value = d; search(null, { exact: true }); };
  const label = (d) => new Date(d + "T12:00:00");
  const btns = days.map((d) => el("button", { class: "day" + (d === date ? " on" : ""), onclick: () => go(d) },
    el("b", {}, label(d).toLocaleDateString("uk-UA", { day: "numeric", month: "long" })),
    el("small", {}, label(d).toLocaleDateString("uk-UA", { weekday: "long" }))));
  box.replaceChildren(
    el("button", { class: "link", onclick: () => go(days[1]) }, "‹"), ...btns,
    el("button", { class: "link", onclick: () => go(days[3]) }, "›"));
  box.hidden = false;
  // дні без вільних місць позначаємо (окремі запити пошуку, тихо)
  days.forEach(async (d, i) => {
    const r = await searchDay(from, to, d, true);
    if (r.ok && !r.trips.some((t) => freeOf(t) > 0)) {
      btns[i].classList.add("none");
      btns[i].querySelector("small").textContent = "немає квитків";
    }
  });
}

// ---------------------------------------------------------------- вагони і місця
async function openTrip(tripId, cls) {
  const r = await call("GET", `/api/trips/${tripId}`);
  if (!r.ok) return alert(`Рейс ${tripId}: ${explain(r)}`);
  await loadPrices(r.data);
  B.trip = r.data; B.cls = cls || classesOf(r.data)[0]?.cls; B.seats = {};
  clearSel();
  $("#trains").hidden = true; $("#days").hidden = true;
  $("#seats-view").hidden = false; $("#checkout").hidden = true;
  step("seats");
  const t = B.trip;
  $("#trip-head").replaceChildren(
    el("div", {}, el("span", { class: "badge" }, t.train_no), " ",
      el("b", {}, `${stationName(t.from)} - ${stationName(t.to)}`), ` · ${fmtDate(t.departure)}, ${fmtTime(t.departure)} - ${fmtTime(t.arrival)} (${fmtDur(t.departure, t.arrival)})`),
    el("button", { class: "link", onclick: backToTrains }, "Змінити потяг"));
  renderClassTabs();
  focusFirstWagon();
  await loadWagons();
  clearInterval(B.timer);
  B.timer = setInterval(() => { if (!$("#seats-view").hidden) loadWagons(true); }, 5000);
}

// Вагон, який панель "Під капотом" порівнює між DC: вибраний, інакше перший вагон класу
function focusFirstWagon() {
  const first = (B.trip.wagons || []).find((w) => w.type === B.cls);
  techFocus(B.trip.trip_id, selList()[0]?.[0] || first?.no);
}

function backToTrains() { closeSeats(); step("train"); $("#trains").hidden = false; $("#days").hidden = false; }
function closeSeats() {
  clearInterval(B.timer);
  techFocus(null);
  $("#seats-view").hidden = true; $("#checkout").hidden = true; $("#selbar").hidden = true;
  $("#trains").hidden = false;
}

function renderClassTabs() {
  $("#class-tabs").replaceChildren(...classesOf(B.trip).map((c) =>
    el("button", { class: "tab" + (c.cls === B.cls ? " on" : ""), onclick: () => { B.cls = c.cls; renderSel(); renderClassTabs(); focusFirstWagon(); loadWagons(); } },
      el("b", {}, `${CLASS_NAME[c.cls]}: ${c.free}`), el("small", {}, `від ${uah(c.price)}`))));
}

async function loadWagons(quiet = false) {
  const wagons = (B.trip.wagons || []).filter((w) => w.type === B.cls);
  const res = await Promise.all(wagons.map((w) =>
    call("GET", `/api/trips/${B.trip.trip_id}/wagons/${w.no}/seats`, { quiet: true })));
  wagons.forEach((w, i) => { if (res[i].ok) B.seats[w.no] = res[i].data.seats; });
  if (!quiet && res[0]) hooks.served?.(res[0]);
  renderWagons(wagons);
}

function renderWagons(wagons) {
  const mine = new Set(B.group && B.group.orders[0]?.trip_id === B.trip.trip_id
    ? B.group.orders.flatMap((o) => o.seats.map((s) => `${o.wagon_no}:${s}`)) : []);
  $("#wagons").replaceChildren(...wagons.map((w) => {
    const seats = B.seats[w.no] || [];
    const free = seats.filter((s) => s.status === "FREE");
    const up = free.filter((s) => s.berth === "верхнє").length, low = free.length - up;
    const cmp = TECH.on && TECH.focus?.wagon === w.no;
    return el("div", { class: "card wagon-card" + (cmp ? " compared" : "") },
      el("div", { class: "wagon-head" }, el("b", {}, `Вагон ${w.no}`),
        el("span", { class: "chip" }, w.type === "СВ" ? `Вільних: ${free.length}` : `Верхніх: ${up} | Нижніх: ${low}`),
        el("span", { class: "muted" }, uah(seats[0]?.price_uah || priceOf(w.no))),
        TECH.on ? (cmp ? el("span", { class: "cmp-tag" }, "порівнюється між DC")
          : el("button", { class: "link small", onclick: () => { techFocus(B.trip.trip_id, w.no); renderWagons(wagons); } }, "порівняти між DC")) : null),
      wagonMap(w, seats, mine));
  }));
}

// Схема: купе по 4 місця (верхні парні над нижніми непарними), СВ по 2, у плацкарті ще бокові 37-54
function wagonMap(w, seats, mine) {
  const byNo = new Map(seats.map((s) => [s.no, s]));
  const seat = (n) => {
    const s = byNo.get(n);
    if (!s) return el("span", { class: "s none" });
    const picked = selHas(w.no, n);
    const my = mine.has(`${w.no}:${n}`);
    const diff = TECH.on && TECH.focus?.wagon === w.no && TECH.diff.has(n);
    return el("button", {
      class: `s ${s.status}` + (picked ? " picked" : "") + (my ? " mine" : "") + (diff ? " diff" : ""),
      disabled: s.status !== "FREE" && !picked,
      title: `місце ${n}, ${s.berth}, ${s.status === "FREE" ? "вільне" : "зайняте"}` + (diff ? ", DC розходяться" : ""),
      onclick: () => toggleSeat(w.no, n),
    }, String(n));
  };
  const comps = [];
  for (let c = 1; c <= 9; c++) {
    let rows;
    if (w.type === "СВ") rows = [[2 * c - 1, 2 * c]];
    else rows = [[4 * c - 2, 4 * c], [4 * c - 3, 4 * c - 1]];   // верхні, нижні
    const side = w.type === "П" ? [36 + 2 * c, 35 + 2 * c] : null;   // бокові: верхнє, нижнє
    comps.push(el("div", { class: "comp" },
      ...rows.map((r) => el("div", { class: "row" }, ...r.map(seat))),
      side ? el("div", { class: "row side" }, ...side.map(seat)) : null));
  }
  return el("div", { class: "wagon-map" + (w.type === "П" ? " plaz" : "") },
    el("div", { class: "wc" }, "WC"), ...comps, el("div", { class: "wc" }, "WC"));
}

// ---------------------------------------------------------------- вибір: до 4 місць у будь-яких вагонах рейсу
const MAX_SEATS = 4;
const selCount = () => [...B.sel.values()].reduce((a, x) => a + x.length, 0);
const selList = () => [...B.sel.entries()].filter(([, x]) => x.length).sort((a, b) => a[0] - b[0])
  .map(([w, x]) => [w, [...x].sort((a, b) => a - b)]);
const selHas = (w, n) => (B.sel.get(w) || []).includes(n);
function clearSel() { B.sel = new Map(); }

function toggleSeat(wagon, n) {
  if (B.group && !B.group.done) return;
  const list = B.sel.get(wagon) || [];
  const i = list.indexOf(n);
  if (i >= 0) list.splice(i, 1);
  else if (selCount() < MAX_SEATS) list.push(n);
  else return alert(`Не більше ${MAX_SEATS} місць в одному замовленні`);
  B.sel.set(wagon, list);
  techFocus(B.trip.trip_id, wagon);
  renderSel();
  renderWagons((B.trip.wagons || []).filter((w) => w.type === B.cls));
}

function priceOf(wagonNo) {
  const s = B.seats[wagonNo];
  if (s?.length) return s[0].price_uah;
  const w = B.trip.wagons.find((x) => x.no === wagonNo);
  return (w && PRICES[B.trip.trip_id]?.[w.type]) || 0;
}
const selTotal = () => selList().reduce((a, [w, x]) => a + priceOf(w) * x.length, 0);
const selText = () => selList().map(([w, x]) => `вагон ${w}: ${x.join(", ")}`).join("; ");

function renderSel() {
  const bar = $("#selbar");
  const n = selCount();
  if (!n) { bar.hidden = true; return; }
  bar.replaceChildren(
    el("div", {}, el("b", {}, `${n} ${plural(n, "місце", "місця", "місць")}`), ` · ${selText()}`,
      el("span", { class: "muted" }, ` · ${uah(selTotal())}`)),
    el("button", { class: "primary", onclick: openCheckout }, "Далі"));
  bar.hidden = false;
}

// ---------------------------------------------------------------- пасажири, бронювання, оплата
function openCheckout() {
  step("pass");
  $("#selbar").hidden = true;
  const box = $("#checkout");
  box.hidden = false;
  let first = true;
  box.replaceChildren(
    el("h2", {}, "Пасажири"),
    el("p", { class: "muted" }, `${B.trip.train_no}, ${stationName(B.trip.from)} - ${stationName(B.trip.to)}, ${fmtDate(B.trip.departure)}`),
    ...selList().flatMap(([w, seats]) => seats.map((n) => el("div", { class: "pass" },
      el("span", { class: "seatno" }, `Вагон ${w}, місце ${n}`),
      el("input", { name: `p${w}_${n}`, placeholder: "Прізвище та ім'я", value: (first && !(first = false)) ? `Пасажир ${userId()}` : "", required: true })))),
    selList().length > 1 ? el("p", { class: "muted" }, `Місця в ${selList().length} вагонах: буде ${selList().length} бронювання, по одному на вагон. ` +
      "Якщо хоч одне не вдасться, решту скасуємо, щоб не тримати частину місць.") : null,
    el("div", { class: "row" },
      el("button", { class: "secondary", onclick: () => { box.hidden = true; step("seats"); renderSel(); } }, "Назад до місць"),
      el("button", { class: "primary", id: "btn-hold", onclick: doHold }, `Забронювати на 10 хв · ${uah(selTotal())}`)),
    el("div", { id: "co-msg", class: "msg" }));
  box.querySelector("input")?.focus();
}

const msg = (text, cls = "") => { const m = $("#co-msg"); if (m) { m.className = "msg " + cls; m.textContent = text; } };

async function withToken(fn) {
  let token = await ensureToken((pos) => msg(`Ви в черзі на продаж: позиція ${pos}`));
  let r = await fn(token);
  if (r.status === 401) { dropToken(); token = await ensureToken((pos) => msg(`Ви в черзі: позиція ${pos}`)); r = await fn(token); }
  return r;
}

// Сага бронювання: hold на кожен вагон паралельно (кожен атомарний, один round trip у своєму шарді).
// Якщо хоч один не вдався, компенсація: DELETE уже створених hold.
async function doHold() {
  const parts = selList();
  const names = {};
  for (const [w, seats] of parts) for (const n of seats) names[`${w}:${n}`] = ($(`#checkout input[name=p${w}_${n}]`).value || "").trim();
  if (Object.values(names).some((x) => !x)) return msg("Вкажіть імена всіх пасажирів", "err");
  $("#btn-hold").disabled = true;
  const t = B.trip;
  try {
    if (parts.length > 1) techNote(`сага: ${parts.length} hold паралельно, по одному на вагон`);
    const res = await Promise.all(parts.map(([w, seats]) => {
      const key = uuid();
      return withToken((token) => call("POST", `/api/booking/trips/${t.trip_id}/holds`, {
        headers: { "Idempotency-Key": key, "X-Admission-Token": token },
        body: { trip_id: t.trip_id, wagon_no: w, seats, user_id: userId() },
      }));
    }));
    const ok = res.filter((r) => r.ok), bad = res.filter((r) => !r.ok);
    if (bad.length) {
      if (ok.length) {
        techNote(`сага: ${bad.length} з ${res.length} hold не вдалися, компенсація: скасовуємо ${ok.length}`);
        await Promise.all(ok.map((r) => withToken((token) => call("DELETE",
          `/api/booking/trips/${t.trip_id}/holds/${r.data.hold_id}`, { headers: { "X-Admission-Token": token } }))));
      }
      const busy = bad.flatMap((r) => r.data?.unavailable_seats || []);
      msg(`Не вдалося забронювати: ${explain(bad[0])}.` + (busy.length ? ` Зайняті: ${busy.join(", ")}.` : "") +
        (ok.length ? " Інші місця цього замовлення звільнено." : ""), "err");
      $("#btn-hold").disabled = false;
      if (bad.some((r) => r.status === 409)) { clearSel(); renderSel(); loadWagons(true); }
      return;
    }
    const gid = uuid();
    B.group = { id: gid, done: false, orders: ok.map((r) => ({
      trip_id: t.trip_id, order_id: r.data.order_id, hold_id: r.data.hold_id, wagon_no: r.data.wagon_no,
      seats: r.data.seats, amount_kop: r.data.amount_kop, expires_at_ms: r.data.expires_at_ms,
      train_no: t.train_no, from: t.from, to: t.to, departure: t.departure, arrival: t.arrival,
      names: Object.fromEntries(r.data.seats.map((n) => [n, names[`${r.data.wagon_no}:${n}`]])),
      pay_key: uuid(), dc: r.dc, group: gid, group_size: ok.length,
    })) };
    B.group.orders.forEach(rememberOrder);
    showPay();
    loadWagons(true);
  } catch (e) {
    msg(String(e.message), "err"); $("#btn-hold").disabled = false;
  }
}

const groupTotal = (g) => g.orders.reduce((a, o) => a + o.amount_kop, 0) / 100;
const groupExpires = (g) => Math.min(...g.orders.map((o) => o.expires_at_ms));

function showPay() {
  step("pay");
  const g = B.group;
  const dcs = [...new Set(g.orders.map((o) => o.dc))].join(", ");
  $("#checkout").replaceChildren(
    el("h2", {}, "Оплата"),
    el("p", {}, `Заброньовано за вами: ${g.orders.map((o) => `вагон ${o.wagon_no}, місця ${o.seats.join(", ")}`).join("; ")}. Сума ${uah(groupTotal(g))}.`),
    el("p", { class: "muted" }, `Бронювання виконав ${dcs} (DC шарда рейсу). Неоплачене бронювання звільниться автоматично.`),
    el("div", { class: "row" },
      el("button", { class: "secondary", onclick: () => cancelGroup(g).then(afterCancel) }, "Скасувати бронювання"),
      el("button", { class: "primary", id: "btn-pay", onclick: () => payGroup(g) }, "Оплатити")),
    el("div", { id: "co-msg", class: "msg" }));
  tick();
}

function tick() {
  const g = B.group, btn = $("#btn-pay");
  if (!g || g.done || !btn) return;
  const left = Math.max(0, Math.round((groupExpires(g) - Date.now()) / 1000));
  btn.textContent = `Оплатити ${uah(groupTotal(g))} (${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")})`;
  if (left > 0) setTimeout(tick, 1000); else { btn.disabled = true; msg("Час бронювання вийшов", "err"); }
}

async function payOrder(o) {
  return withToken((token) => call("POST", `/api/booking/trips/${o.trip_id}/orders/${o.order_id}/pay`, {
    headers: { "Idempotency-Key": o.pay_key, "X-Admission-Token": token },
    body: { trip_id: o.trip_id, order_id: o.order_id, passengers: o.seats.map((n) => ({ seat_no: n, name: (o.names || {})[n] || `Пасажир ${userId()}` })) },
  }));
}

const refundTicket = (o, t) => withToken((token) => call("POST", `/api/booking/trips/${o.trip_id}/tickets/${t.ticket_id}/refund`,
  { headers: { "Idempotency-Key": uuid(), "X-Admission-Token": token } }));

// Сага оплати: замовлення по черзі; якщо одне не оплатилось, компенсація: повернути вже оформлені квитки
// і скасувати ще не оплачені hold. Повтор оплати безпечний: той самий Idempotency-Key.
async function payGroup(g) {
  $("#btn-pay").disabled = true;
  const paid = [];
  for (const o of g.orders) {
    const r = await payOrder(o);
    if (r.ok) { paid.push({ o, tickets: r.data.tickets || [] }); continue; }
    if (r.status !== 402 && r.status !== 410) {   // 503 і т. п.: стан невідомий, можна повторити тим самим ключем
      msg(`Оплата не пройшла: ${explain(r)}. Спробуйте ще раз.`, "err");
      $("#btn-pay").disabled = false;
      return;
    }
    // неоплачені hold, включно з цим: після 402/410 сервер уже звільнив місця, DELETE ідемпотентний (204/410)
    const rest = g.orders.filter((x) => !paid.some((p) => p.o === x));
    const nt = paid.reduce((a, p) => a + p.tickets.length, 0);
    techNote(`сага: оплата вагона ${o.wagon_no} не пройшла (${r.status}), компенсація: ` +
      `${nt ? `повернути ${nt} ${plural(nt, "квиток", "квитки", "квитків")}, ` : ""}скасувати ${rest.length} hold`);
    await Promise.all([
      ...paid.flatMap((p) => p.tickets.map((t) => refundTicket(p.o, t))),
      ...rest.map((x) => cancelOrder(x)),
    ]);
    g.done = true;
    msg(`Оплата не пройшла: ${explain(r)}.` + (paid.length ? " Уже оформлені квитки цього замовлення повернено, гроші повертаються." : ""), "err");
    loadWagons(true);
    return;
  }
  g.done = true;
  afterPay(paid.flatMap((p) => p.tickets));
}

function afterPay(tickets) {
  const box = $("#checkout");
  box.replaceChildren(
    el("h2", {}, "Квитки оформлено"),
    el("ul", { class: "tickets" }, ...tickets.map((t) =>
      el("li", {}, el("b", {}, `Вагон ${t.wagon_no}, місце ${t.seat_no}`), ` · ${t.passenger_name} · ${uah(t.price_kop / 100)}`))),
    el("div", { class: "row" },
      el("a", { class: "button primary", href: "#/mine" }, "Мої квитки"),
      el("button", { class: "secondary", onclick: () => { B.group = null; clearSel(); box.hidden = true; step("seats"); loadWagons(); } }, "Купити ще")));
  loadWagons(true);
}

async function cancelOrder(o) {
  return withToken((token) => call("DELETE", `/api/booking/trips/${o.trip_id}/holds/${o.hold_id}`, { headers: { "X-Admission-Token": token } }));
}
async function cancelGroup(g) {
  const res = await Promise.all(g.orders.map(cancelOrder));
  return res.find((r) => !r.ok && r.status !== 410) || res[0];
}

function afterCancel(r) {
  if (!r.ok && r.status !== 410) return msg(`Скасувати не вдалося: ${explain(r)}`, "err");
  B.group = null; clearSel();
  $("#checkout").hidden = true; step("seats"); loadWagons();
}

// ---------------------------------------------------------------- мої квитки
const STATUS_UA = {
  CREATED: "заброньовано, чекає оплати", PAYMENT_PENDING: "оплата обробляється", PAID: "оплачено",
  TICKETED: "квитки оформлено", PAYMENT_FAILED: "оплата не пройшла", EXPIRED: "бронювання скасовано або прострочене",
  REFUNDED: "повернено",
};

async function renderMine() {
  const box = $("#mine");
  const list = myOrders();
  if (!list.length) { box.replaceChildren(el("p", { class: "card empty" }, "Ще немає замовлень. ", el("a", { href: "#/" }, "Купити квиток"))); return; }
  box.replaceChildren(el("p", { class: "muted" }, "Завантаження..."));
  let token;
  try { token = await ensureToken((pos) => box.replaceChildren(el("p", { class: "muted" }, `Черга допуску: позиція ${pos}`))); }
  catch (e) { box.replaceChildren(el("p", { class: "err" }, String(e.message))); return; }
  const res = await Promise.all(list.map((o) => call("GET", `/api/booking/trips/${o.trip_id}/orders/${o.order_id}`,
    { headers: { "X-Admission-Token": token }, quiet: true })));
  box.replaceChildren(...list.map((o, i) => orderCard(o, res[i])));
}

function orderCard(o, r) {
  const cur = r.ok ? r.data : null;
  const status = cur?.status || "?";
  const active = status === "CREATED" && (cur.expires_at_ms || o.expires_at_ms) > Date.now();
  const tickets = cur?.tickets || [];
  const reload = () => renderMine();
  const act = async (fn) => { const x = await fn(); if (!x.ok && x.status !== 410) alert(explain(x)); reload(); };
  return el("article", { class: "card order " + status },
    el("div", { class: "order-head" },
      el("span", { class: "badge" }, o.train_no || o.trip_id),
      el("b", {}, `${stationName(o.from)} - ${stationName(o.to)}`),
      el("span", { class: "muted" }, `${fmtDate(o.departure)}, ${fmtTime(o.departure)}`),
      el("span", { class: "status" }, r.ok ? STATUS_UA[status] || status : `не вдалося прочитати: ${explain(r)}`)),
    el("div", {}, `Вагон ${o.wagon_no}, місця ${o.seats.join(", ")} · ${uah((cur?.amount_kop ?? o.amount_kop) / 100)}`,
      o.group_size > 1 ? el("span", { class: "muted" }, ` · частина покупки з ${o.group_size} вагонів`) : null,
      el("span", { class: "muted" }, r.dc ? ` · стан з ${r.dc}` : "")),
    tickets.length ? el("ul", { class: "tickets" }, ...tickets.map((t) => el("li", {},
      `Місце ${t.seat_no} · ${t.passenger_name} · `, el("span", { class: "tstatus " + t.status }, t.status === "ACTIVE" ? "дійсний" : "повернено"),
      t.status === "ACTIVE" ? el("button", { class: "link", onclick: () => confirm(`Повернути квиток на місце ${t.seat_no}?`) &&
        act(() => withToken((tok) => call("POST", `/api/booking/trips/${o.trip_id}/tickets/${t.ticket_id}/refund`,
          { headers: { "Idempotency-Key": uuid(), "X-Admission-Token": tok } }))) }, "Повернути") : null))) : null,
    active ? el("div", { class: "row" },
      el("button", { class: "primary", onclick: () => act(() => payOrder(o)) }, "Оплатити"),
      el("button", { class: "secondary", onclick: () => act(() => cancelOrder(o)) }, "Скасувати бронювання"),
      el("span", { class: "muted" }, `до ${new Date(cur.expires_at_ms || o.expires_at_ms).toLocaleTimeString("uk-UA")}`)) : null);
}

// ---------------------------------------------------------------- маршрутизація і старт
function route() {
  const mine = location.hash.startsWith("#/mine");
  $("#view-buy").hidden = mine; $("#view-mine").hidden = !mine;
  $("#nav-buy").classList.toggle("on", !mine); $("#nav-mine").classList.toggle("on", mine);
  if (mine) { $("#selbar").hidden = true; renderMine(); }
}

function showServed(r) {
  const s = $("#served");
  s.textContent = `${r.method} ${r.path.split("?")[0]}: ${r.status || "ERR"}, ${r.dc || "?"}, ${r.ms} мс`;
}

async function main() {
  hooks.served = showServed;
  techInit(await loadConfig());
  TECH.onDiff = () => { if (!$("#seats-view").hidden) renderWagons((B.trip.wagons || []).filter((w) => w.type === B.cls)); };
  $("#who").textContent = `#${userId()}`;
  $("#who-change").addEventListener("click", () => {
    const v = +prompt("user_id (1..100000)", userId());
    if (v >= 1 && v <= 100000) { setUserId(v); $("#who").textContent = `#${v}`; route(); }
  });
  await loadStations();
  attachAutocomplete($("#from")); attachAutocomplete($("#to"));
  $("#swap").addEventListener("click", () => {
    const f = $("#from"), t = $("#to"); const fc = codeOf(f), tc = codeOf(t);
    setStation(f, tc); setStation(t, fc);
  });
  $("#search").addEventListener("submit", search);
  const pop = [["KYIV", "LVIV"], ["KYIV", "ODESA"], ["KYIV", "KHARKIV"], ["LVIV", "ODESA"], ["KYIV", "DNIPRO"]];
  $("#popular").replaceChildren("Популярні: ", ...pop.flatMap(([a, b], i) => [i ? ", " : "",
    el("button", { class: "link", onclick: () => { setStation($("#from"), a); setStation($("#to"), b); search(); } },
      `${stationName(a).split("-")[0]} - ${stationName(b).split("-")[0]}`)]));

  const p = new URLSearchParams(location.hash.split("?")[1] || "");
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  setStation($("#from"), p.get("from") || "KYIV");
  setStation($("#to"), p.get("to") || "LVIV");
  $("#date").value = p.get("date") || tomorrow;
  window.addEventListener("hashchange", route);
  route();
  if (!location.hash.startsWith("#/mine")) {
    await search();
    if (p.get("trip")) openTrip(+p.get("trip"), p.get("cls"));   // пряме посилання на рейс і клас
  }
}

main();
