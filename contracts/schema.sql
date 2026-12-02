-- contracts/schema.sql
-- Схема PostgreSQL / Citus для UZ Booking. Власник: Р2.
-- Джерело: ARCHITECTURE.md розділ 5, diagrams/04_data_model.drawio.
--
-- Правила:
--   * усі таблиці бронювання розподілені за trip_id і colocated з seat_inventory;
--   * PK і UNIQUE кожної розподіленої таблиці містять trip_id;
--   * час у запитах лише параметром $now з застосунку, now() у WHERE не використовуємо;
--   * hold робить одна функція book_hold(...) за один round trip (реалізація в S1, сигнатура нижче).
--
-- Файл працює і на звичайному PostgreSQL 18 (S1), і на Citus 14 (S6):
-- блок розподілу таблиць наприкінці виконується, лише якщо встановлено розширення citus.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- Типи станів (див. diagrams/08_state_machines.drawio)
-- ---------------------------------------------------------------------------
CREATE TYPE seat_status    AS ENUM ('FREE', 'HELD', 'SOLD');
CREATE TYPE hold_status    AS ENUM ('ACTIVE', 'CONFIRMED', 'EXPIRED', 'CANCELLED');
CREATE TYPE order_status   AS ENUM ('CREATED', 'PAYMENT_PENDING', 'PAID', 'TICKETED',
                                    'PAYMENT_FAILED', 'EXPIRED', 'REFUNDED');
CREATE TYPE payment_status AS ENUM ('PENDING', 'SUCCEEDED', 'FAILED', 'REFUNDED');
CREATE TYPE ticket_status  AS ENUM ('ACTIVE', 'REFUNDED');
CREATE TYPE seat_event_type AS ENUM ('SeatHeld', 'SeatReleased', 'SeatSold');

-- ---------------------------------------------------------------------------
-- Reference-таблиця: копія на кожному вузлі
-- ---------------------------------------------------------------------------
CREATE TABLE users (
    user_id    bigint      PRIMARY KEY,
    name       text        NOT NULL,
    created_at timestamptz NOT NULL
);

-- ---------------------------------------------------------------------------
-- Розподілені таблиці (ключ trip_id)
-- ---------------------------------------------------------------------------
CREATE TABLE seat_inventory (
    trip_id    bigint       NOT NULL,
    wagon_no   smallint     NOT NULL,
    seat_no    smallint     NOT NULL,
    seat_class text         NOT NULL,            -- 'П' | 'К' | 'СВ' (див. dataset.md)
    price_uah  numeric(8,2) NOT NULL,
    status     seat_status  NOT NULL DEFAULT 'FREE',
    hold_id    uuid,
    hold_until timestamptz,
    version    int          NOT NULL DEFAULT 0,
    PRIMARY KEY (trip_id, wagon_no, seat_no),
    CHECK ((status = 'FREE') = (hold_id IS NULL) OR status = 'SOLD')
);
-- для Hold Expirer: прострочені hold шукаємо без повного скану
CREATE INDEX seat_inventory_held_until ON seat_inventory (hold_until) WHERE status = 'HELD';

CREATE TABLE holds (
    trip_id    bigint      NOT NULL,
    hold_id    uuid        NOT NULL,
    user_id    bigint      NOT NULL,
    wagon_no   smallint    NOT NULL,
    seats      smallint[]  NOT NULL CHECK (cardinality(seats) BETWEEN 1 AND 4),
    expires_at timestamptz NOT NULL,
    status     hold_status NOT NULL DEFAULT 'ACTIVE',
    created_at timestamptz NOT NULL,
    PRIMARY KEY (trip_id, hold_id)
);
CREATE INDEX holds_active_expires ON holds (expires_at) WHERE status = 'ACTIVE';

CREATE TABLE orders (
    trip_id         bigint       NOT NULL,
    order_id        uuid         NOT NULL,
    hold_id         uuid         NOT NULL,
    user_id         bigint       NOT NULL,
    idempotency_key text         NOT NULL,          -- заголовок Idempotency-Key запиту POST holds
    amount_uah      numeric(10,2) NOT NULL,
    status          order_status NOT NULL DEFAULT 'CREATED',
    created_at      timestamptz  NOT NULL,
    updated_at      timestamptz  NOT NULL,
    PRIMARY KEY (trip_id, order_id),
    UNIQUE (trip_id, idempotency_key)
);

CREATE TABLE payments (
    trip_id         bigint         NOT NULL,
    payment_id      uuid           NOT NULL,
    order_id        uuid           NOT NULL,
    provider_ref    text,                            -- id платежу в Payment Mock
    idempotency_key text           NOT NULL,         -- той самий ключ при ретраях до Payment Mock
    amount_uah      numeric(10,2)  NOT NULL,
    status          payment_status NOT NULL DEFAULT 'PENDING',
    attempts        int            NOT NULL DEFAULT 0,
    created_at      timestamptz    NOT NULL,
    updated_at      timestamptz    NOT NULL,
    PRIMARY KEY (trip_id, payment_id),
    UNIQUE (trip_id, idempotency_key)
);

CREATE TABLE tickets (
    trip_id        bigint        NOT NULL,
    ticket_id      uuid          NOT NULL,
    order_id       uuid          NOT NULL,
    wagon_no       smallint      NOT NULL,
    seat_no        smallint      NOT NULL,
    passenger_name text          NOT NULL,
    price_uah      numeric(8,2)  NOT NULL,
    status         ticket_status NOT NULL DEFAULT 'ACTIVE',
    created_at     timestamptz   NOT NULL,
    PRIMARY KEY (trip_id, ticket_id)
);
-- Другий рубіж: на місці не більше одного активного квитка (інваріант для Invariant Checker)
CREATE UNIQUE INDEX tickets_one_active_per_seat
    ON tickets (trip_id, wagon_no, seat_no) WHERE status = 'ACTIVE';

CREATE TABLE outbox (
    trip_id      bigint          NOT NULL,
    event_id     bigserial       NOT NULL,
    type         seat_event_type NOT NULL,
    payload      bytea           NOT NULL,           -- SeatEvent: JSON або Protobuf (events.md)
    content_type text            NOT NULL DEFAULT 'application/json',
    created_at   timestamptz     NOT NULL,
    published_at timestamptz,
    PRIMARY KEY (trip_id, event_id)
);
-- для Outbox Relay. Citus не виконує FOR UPDATE у multi-shard запиті (S8), тому relay спершу бере рейси з
-- backlog (SELECT trip_id ... WHERE published_at IS NULL GROUP BY trip_id, без блокувань), потім на кожен рейс
-- router-транзакція: SELECT ... WHERE trip_id = $1 AND published_at IS NULL ORDER BY event_id
--                    FOR UPDATE SKIP LOCKED LIMIT n
CREATE INDEX outbox_unpublished ON outbox (event_id) WHERE published_at IS NULL;

-- ---------------------------------------------------------------------------
-- Альтернатива для експерименту E4: ключ trip_wagon = trip_id * 32 + wagon_no.
-- Hold лише в межах одного вагона, тож він і тут локальний для одного шарда.
-- Решта таблиць для E4 (holds_tw, orders_tw, outbox_tw, colocated з seat_inventory_tw) і функція
-- book_hold_tw(p_trip_wagon, ...) лежать у db/trip_wagon.sql (S6); Booking API з INVENTORY_KEY=trip_wagon.
-- ---------------------------------------------------------------------------
CREATE TABLE seat_inventory_tw (
    trip_wagon bigint       NOT NULL,                -- trip_id * 32 + wagon_no
    trip_id    bigint       NOT NULL,
    wagon_no   smallint     NOT NULL,
    seat_no    smallint     NOT NULL,
    seat_class text         NOT NULL,
    price_uah  numeric(8,2) NOT NULL,
    status     seat_status  NOT NULL DEFAULT 'FREE',
    hold_id    uuid,
    hold_until timestamptz,
    version    int          NOT NULL DEFAULT 0,
    PRIMARY KEY (trip_wagon, seat_no),
    CHECK (trip_wagon = trip_id * 32 + wagon_no)
);

-- ---------------------------------------------------------------------------
-- Контракт функції hold (реалізація в S1, Р2)
-- ---------------------------------------------------------------------------
-- book_hold(
--     p_trip_id         bigint,
--     p_wagon_no        smallint,
--     p_seats           smallint[],     -- 1..4 місця одного вагона
--     p_user_id         bigint,
--     p_hold_id         uuid,           -- генерує застосунок
--     p_order_id        uuid,           -- генерує застосунок
--     p_idempotency_key text,
--     p_now             timestamptz,    -- $now із застосунку
--     p_ttl             interval        -- '10 min'
-- ) RETURNS TABLE (
--     result     text,                  -- 'OK' | 'REPLAY' | 'SEAT_TAKEN'
--     hold_id    uuid,
--     order_id   uuid,
--     expires_at timestamptz,
--     seats      smallint[],            -- при SEAT_TAKEN: місця, які не вдалося взяти
--     amount_uah numeric
-- )
-- Поведінка:
--   * REPLAY: вже є orders з (trip_id, idempotency_key), повертаємо існуючий hold без змін;
--   * OK: UPDATE seat_inventory ... WHERE status = 'FREE' OR (status = 'HELD' AND hold_until < p_now),
--     повернулось cardinality(p_seats) рядків: INSERT holds, orders, outbox (SeatHeld;
--     для перехоплених прострочених місць спершу SeatReleased, див. events.md);
--   * SEAT_TAKEN: менше рядків, усе відкочується (виняток усередині функції або savepoint).
-- У Citus: create_distributed_function('book_hold(...)', 'p_trip_id', colocate_with := 'seat_inventory'),
-- тоді виклик делегується на worker шарда цілим, один round trip.

-- ---------------------------------------------------------------------------
-- Розподіл у Citus (лише якщо є розширення; на звичайному PostgreSQL пропускається)
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'citus') THEN
        PERFORM create_reference_table('users');
        PERFORM create_distributed_table('seat_inventory', 'trip_id');
        PERFORM create_distributed_table('holds',    'trip_id', colocate_with => 'seat_inventory');
        PERFORM create_distributed_table('orders',   'trip_id', colocate_with => 'seat_inventory');
        PERFORM create_distributed_table('payments', 'trip_id', colocate_with => 'seat_inventory');
        PERFORM create_distributed_table('tickets',  'trip_id', colocate_with => 'seat_inventory');
        PERFORM create_distributed_table('outbox',   'trip_id', colocate_with => 'seat_inventory');
        PERFORM create_distributed_table('seat_inventory_tw', 'trip_wagon', colocate_with => 'none');
    END IF;
END $$;
