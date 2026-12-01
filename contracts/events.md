# Події seat-events

Власник: Р3. Пише Р2 (outbox у транзакції Booking API і Hold Expirer), переносить Outbox Relay, читає Availability Projector.

## Топік

| Параметр | Значення |
|---|---|
| Ім'я | `seat-events` |
| Партиції | 6 |
| Ключ | `trip_id` десятковим рядком (`"129"`), тож події одного рейсу впорядковані |
| Значення | `SeatEvent` з `booking.proto`, JSON або Protobuf |
| Заголовок `content-type` | `application/json` або `application/x-protobuf` (те саме, що `outbox.content_type`) |
| Заголовок `event-id` | `outbox.event_id` |
| Retention | 24 год |
| Брокер | Redpanda, `advertised_kafka_addr` = адреса хоста + порт x9092 з `.env` |

## Типи

| Тип | Коли | Зміна вільних місць |
|---|---|---|
| `SeatHeld` | `book_hold` успішний | `-n` |
| `SeatReleased` | скасування, прострочення, відмова оплати, повернення, перехоплення простроченого місця | `+n` |
| `SeatSold` | confirm після оплати (HELD у SOLD) | 0 (місця вже не вільні), змінюється лише стан у `seats` |

`reason` у `SeatReleased`: `RELEASE_CANCELLED`, `RELEASE_EXPIRED`, `RELEASE_EXPIRED_TAKEOVER`, `RELEASE_PAYMENT_FAILED`, `RELEASE_REFUND`.

**Перехоплення простроченого місця.** Якщо `book_hold` забрав місце з простроченим чужим hold (`HELD`, `hold_until < $now`), він у тій самій транзакції пише спершу `SeatReleased` (`RELEASE_EXPIRED_TAKEOVER`, старий `hold_id`) для цих місць, потім `SeatHeld`. Hold Expirer звільняє лише місця, де `hold_id` досі старий, тож подвійного `+n` не буде.

## JSON-приклад

```json
{"event_id": 5012, "type": "SEAT_HELD", "trip_id": 129, "wagon_no": 5, "seats": [14, 15],
 "seat_class": "К", "hold_id": "6f1c...", "reason": "RELEASE_REASON_UNSPECIFIED",
 "occurred_at_ms": 1798675200000, "dc": "dc-b"}
```

Імена значень enum у JSON такі самі, як у `booking.proto` (`SEAT_HELD`, `SEAT_RELEASED`, `SEAT_SOLD`).

## Гарантії

- Доставка at-least-once: Relay може опублікувати подію двічі (впав між produce і `published_at`).
- Порядок гарантований у межах `trip_id` (одна партиція і один шард).
- Projector ідемпотентний: тримає в `availability.recent_event_ids` останні 1 000 застосованих `event_id` рейсу і пропускає повтори (фільтр у тому самому `updateOne`, див. `mongo.md`). Offset не годиться: повторна публікація отримує новий offset, а транзакція з меншим `event_id` може закомітитись пізніше за транзакцію з більшим. `event_id` унікальний лише в межах `trip_id`, тому ключ дедуплікації для логів і checker: `(trip_id, event_id)`.
- Лаг проєкції вимірюємо як `now - occurred_at_ms` у момент застосування (метрика в `observability.md`).
