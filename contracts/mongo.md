# Документи MongoDB

Власник: Р3. Replica set `rs0`, база `uz`. Члени rs0 задаються адресою хоста + портом x7017 з `.env` (`MONGO_RS_MEMBERS`), не іменами контейнерів.

Класи місць: `П` (плацкарт), `К` (купе), `СВ`. Параметри даних: `dataset.md`.

## stations

```js
{ _id: "KYIV", name: "Київ-Пасажирський", geo: { lat: 50.44, lon: 30.49 } }
```

## trips

Каталог, один документ на рейс. Пише лише seed.

```js
{
  _id: 129,                          // trip_id
  train_id: 1, train_no: "001К",
  from: "KYIV", to: "LVIV",
  stops: [ { station: "KYIV", arr: null, dep: ISODate(...) }, ..., { station: "LVIV", arr: ISODate(...), dep: null } ],
  departure: ISODate(...), arrival: ISODate(...),
  date: "2026-12-31",                // день відправлення, для пошуку
  sale_opens_at: ISODate(...),
  wagons: [ { no: 1, type: "СВ", layout_id: "sv_18", price_uah: 1800 }, ... ]
}
```

Індекси: `{ from: 1, to: 1, date: 1 }`.

## wagon_layouts

```js
{ _id: "kupe_36", type: "К", seats: [ { no: 1, berth: "нижнє", compartment: 1 }, ... ] }
```

## availability (проєкція)

Пише лише Availability Projector з подій `seat-events`. Один документ на рейс.

```js
{
  _id: 129,                          // trip_id
  by_class: { "П": 486, "К": 180, "СВ": 18 },   // вільні місця
  by_wagon: { "1": 18, "2": 36, ... },
  seats: { "5": { "14": "HELD", "15": "HELD" } }, // лише не FREE місця, для схеми вагона
  updated_at: ISODate(...),
  recent_event_ids: [5011, 5012],   // останні 1 000 застосованих event_id рейсу, для ідемпотентності
}
```

Оновлення: один `updateOne` з `$inc` по `by_class` / `by_wagon` і `$set` / `$unset` по `seats`, з фільтром `{ _id: trip_id, recent_event_ids: { $ne: event_id } }` і `$push: { recent_event_ids: { $each: [event_id], $slice: -1000 } }`. Повтор події не знаходить документ і нічого не змінює.
Читання: Search API з `readPreference=nearest` (або `secondaryPreferred`), кеш у Redis TTL 1 с.

## wagon_inventory (лише E3, PG vs Mongo)

Альтернативний інвентар, не використовується основним шляхом. Один документ на вагон.

```js
{
  _id: "129:5",                      // "trip_id:wagon_no"
  trip_id: 129, wagon_no: 5, type: "К",
  seats: [ { no: 1, status: "FREE", hold_id: null, hold_until: null }, ... ],
  version: 0
}
```

Hold: один `findOneAndUpdate` з `writeConcern: { w: "majority" }`:

```js
filter: { _id: "129:5",
          "seats.no": { $all: [14, 15] },          // усі місця існують (інакше arrayFilters нічого не змінять)
          "seats.hold_id": { $ne: h },             // ключ ще не використано в цьому вагоні
          seats: { $not: { $elemMatch: { no: { $in: [14, 15] },
          $or: [ { status: "SOLD" }, { status: "HELD", hold_until: { $gte: now } } ] } } } }
update: { $set: { "seats.$[s].status": "HELD", "seats.$[s].hold_id": h, "seats.$[s].hold_until": now + 10 хв },
          $inc: { version: 1 } }
arrayFilters: [ { "s.no": { $in: [14, 15] } } ]
```

`now` передає застосунок, як і в PostgreSQL. Атомарність дає те, що оновлення одного документа атомарне.
`h = uuid5("<trip_id>:<Idempotency-Key>")` (S8): ідемпотентність без окремої колекції. Якщо документ не знайдено, застосунок читає його: усі обрані місця з `hold_id = h` дають REPLAY, частина з `h` дає KEY_REUSED (422), інакше SEAT_TAKEN з переліком зайнятих місць.
