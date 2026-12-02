-- db/trip_wagon.sql
-- Варіант ключа trip_wagon = trip_id * 32 + wagon_no для E4 (Р2). Застосовується після contracts/schema.sql
-- і db/booking_functions.sql, ідемпотентний.
--
-- seat_inventory_tw є в schema.sql. Щоб hold за trip_wagon робив ту саму роботу, що book_hold
-- (UPDATE місць + INSERT hold, order, outbox) і лишався на одному шарді, тут colocated з
-- seat_inventory_tw таблиці holds_tw, orders_tw, outbox_tw (schema.sql: "додаються в S7, якщо знадобляться").
-- Лише hold: оплата, скасування і Hold Expirer працюють з таблицями trip_id. Прострочені місця
-- забирає наступний hold (як у book_hold), тому для E4 досить малого HOLD_TTL_S.

CREATE TABLE IF NOT EXISTS holds_tw (
    trip_wagon bigint      NOT NULL,
    trip_id    bigint      NOT NULL,
    hold_id    uuid        NOT NULL,
    user_id    bigint      NOT NULL,
    wagon_no   smallint    NOT NULL,
    seats      smallint[]  NOT NULL CHECK (cardinality(seats) BETWEEN 1 AND 4),
    expires_at timestamptz NOT NULL,
    status     hold_status NOT NULL DEFAULT 'ACTIVE',
    created_at timestamptz NOT NULL,
    PRIMARY KEY (trip_wagon, hold_id)
);

CREATE TABLE IF NOT EXISTS orders_tw (
    trip_wagon      bigint        NOT NULL,
    trip_id         bigint        NOT NULL,
    order_id        uuid          NOT NULL,
    hold_id         uuid          NOT NULL,
    user_id         bigint        NOT NULL,
    idempotency_key text          NOT NULL,
    amount_uah      numeric(10,2) NOT NULL,
    status          order_status  NOT NULL DEFAULT 'CREATED',
    created_at      timestamptz   NOT NULL,
    updated_at      timestamptz   NOT NULL,
    PRIMARY KEY (trip_wagon, order_id),
    UNIQUE (trip_wagon, idempotency_key)
);

CREATE TABLE IF NOT EXISTS outbox_tw (
    trip_wagon   bigint          NOT NULL,
    event_id     bigserial       NOT NULL,
    trip_id      bigint          NOT NULL,
    type         seat_event_type NOT NULL,
    payload      bytea           NOT NULL,
    content_type text            NOT NULL DEFAULT 'application/json',
    created_at   timestamptz     NOT NULL,
    published_at timestamptz,
    PRIMARY KEY (trip_wagon, event_id)
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'citus') THEN
        IF NOT EXISTS (SELECT 1 FROM pg_dist_partition WHERE logicalrelid = 'holds_tw'::regclass) THEN
            PERFORM create_distributed_table('holds_tw',  'trip_wagon', colocate_with => 'seat_inventory_tw');
            PERFORM create_distributed_table('orders_tw', 'trip_wagon', colocate_with => 'seat_inventory_tw');
            PERFORM create_distributed_table('outbox_tw', 'trip_wagon', colocate_with => 'seat_inventory_tw');
        END IF;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION uz_outbox_tw_put(
    p_trip_wagon bigint,
    p_trip_id    bigint,
    p_type       seat_event_type,
    p_wagon_no   smallint,
    p_seats      smallint[],
    p_class      text,
    p_hold_id    uuid,
    p_reason     text,
    p_now        timestamptz
) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_eid bigint := nextval(pg_get_serial_sequence('outbox_tw', 'event_id'));
BEGIN
    INSERT INTO outbox_tw (trip_wagon, event_id, trip_id, type, payload, content_type, created_at)
    VALUES (p_trip_wagon, v_eid, p_trip_id, p_type,
            convert_to(json_build_object(
                'event_id', v_eid,
                'type', CASE p_type WHEN 'SeatHeld' THEN 'SEAT_HELD'
                                    WHEN 'SeatReleased' THEN 'SEAT_RELEASED'
                                    ELSE 'SEAT_SOLD' END,
                'trip_id', p_trip_id, 'wagon_no', p_wagon_no, 'seats', p_seats, 'seat_class', p_class,
                'hold_id', p_hold_id, 'reason', coalesce(p_reason, 'RELEASE_REASON_UNSPECIFIED'),
                'occurred_at_ms', (extract(epoch FROM p_now) * 1000)::bigint,
                'dc', coalesce(current_setting('uz.dc', true), '')
            )::text, 'UTF8'),
            'application/json', p_now);
END $$;

-- book_hold_tw: як book_hold (контракт у schema.sql), але за ключем trip_wagon.
-- p_trip_wagon перший аргумент: за ним Citus делегує виклик на шард.
CREATE OR REPLACE FUNCTION book_hold_tw(
    p_trip_wagon      bigint,
    p_trip_id         bigint,
    p_wagon_no        smallint,
    p_seats           smallint[],
    p_user_id         bigint,
    p_hold_id         uuid,
    p_order_id        uuid,
    p_idempotency_key text,
    p_now             timestamptz,
    p_ttl             interval
) RETURNS TABLE (
    result     text,
    hold_id    uuid,
    order_id   uuid,
    expires_at timestamptz,
    seats      smallint[],
    amount_uah numeric
)
LANGUAGE plpgsql AS $$
DECLARE
    v_seats    smallint[];
    v_n        int;
    v_got      int;
    v_amount   numeric;
    v_class    text;
    v_takeover jsonb;
    v_expires  timestamptz := p_now + p_ttl;
    r          record;
BEGIN
    IF p_trip_wagon <> p_trip_id * 32 + p_wagon_no THEN
        RAISE EXCEPTION 'trip_wagon <> trip_id * 32 + wagon_no' USING ERRCODE = '22023';
    END IF;
    SELECT array_agg(DISTINCT s ORDER BY s) INTO v_seats FROM unnest(p_seats) s;
    v_n := coalesce(cardinality(v_seats), 0);
    IF v_n NOT BETWEEN 1 AND 4 THEN
        RAISE EXCEPTION 'seats: 1..4 distinct' USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
        SELECT 'REPLAY'::text, o.hold_id, o.order_id, h.expires_at, h.seats, o.amount_uah
          FROM orders_tw o JOIN holds_tw h ON h.trip_wagon = o.trip_wagon AND h.hold_id = o.hold_id
         WHERE o.trip_wagon = p_trip_wagon AND o.idempotency_key = p_idempotency_key;
    IF FOUND THEN RETURN; END IF;

    BEGIN
        WITH upd AS (
            UPDATE seat_inventory_tw si
               SET status = 'HELD', hold_id = p_hold_id, hold_until = v_expires,
                   version = si.version + 1
             WHERE si.trip_wagon = p_trip_wagon AND si.seat_no = ANY (v_seats)
               AND (si.status = 'FREE' OR (si.status = 'HELD' AND si.hold_until < p_now))
            RETURNING si.seat_no, si.price_uah, si.seat_class,
                      old.status AS old_status, old.hold_id AS old_hold
        )
        SELECT count(*), sum(u.price_uah), min(u.seat_class),
               coalesce(jsonb_agg(jsonb_build_object('h', u.old_hold, 's', u.seat_no))
                        FILTER (WHERE u.old_status = 'HELD'), '[]'::jsonb)
          INTO v_got, v_amount, v_class, v_takeover
          FROM upd u;

        IF v_got < v_n THEN
            RAISE EXCEPTION USING ERRCODE = 'UZ409';
        END IF;

        FOR r IN
            SELECT (e->>'h')::uuid AS old_hold,
                   array_agg((e->>'s')::smallint ORDER BY (e->>'s')::smallint) AS s
              FROM jsonb_array_elements(v_takeover) e GROUP BY 1
        LOOP
            UPDATE holds_tw h SET status = 'EXPIRED'
             WHERE h.trip_wagon = p_trip_wagon AND h.hold_id = r.old_hold AND h.status = 'ACTIVE';
            PERFORM uz_outbox_tw_put(p_trip_wagon, p_trip_id, 'SeatReleased', p_wagon_no, r.s, v_class,
                                     r.old_hold, 'RELEASE_EXPIRED_TAKEOVER', p_now);
        END LOOP;

        INSERT INTO holds_tw (trip_wagon, trip_id, hold_id, user_id, wagon_no, seats, expires_at, status, created_at)
        VALUES (p_trip_wagon, p_trip_id, p_hold_id, p_user_id, p_wagon_no, v_seats, v_expires, 'ACTIVE', p_now);

        INSERT INTO orders_tw (trip_wagon, trip_id, order_id, hold_id, user_id, idempotency_key, amount_uah,
                               status, created_at, updated_at)
        VALUES (p_trip_wagon, p_trip_id, p_order_id, p_hold_id, p_user_id, p_idempotency_key, v_amount,
                'CREATED', p_now, p_now);

        PERFORM uz_outbox_tw_put(p_trip_wagon, p_trip_id, 'SeatHeld', p_wagon_no, v_seats, v_class,
                                 p_hold_id, NULL, p_now);

        RETURN QUERY SELECT 'OK'::text, p_hold_id, p_order_id, v_expires, v_seats, v_amount;
        RETURN;
    EXCEPTION
        WHEN SQLSTATE 'UZ409' THEN NULL;
        WHEN unique_violation THEN NULL;
    END;

    RETURN QUERY
        SELECT 'REPLAY'::text, o.hold_id, o.order_id, h.expires_at, h.seats, o.amount_uah
          FROM orders_tw o JOIN holds_tw h ON h.trip_wagon = o.trip_wagon AND h.hold_id = o.hold_id
         WHERE o.trip_wagon = p_trip_wagon AND o.idempotency_key = p_idempotency_key;
    IF FOUND THEN RETURN; END IF;

    RETURN QUERY
        SELECT 'SEAT_TAKEN'::text, NULL::uuid, NULL::uuid, NULL::timestamptz,
               coalesce(array_agg(s ORDER BY s), '{}')::smallint[], NULL::numeric
          FROM unnest(v_seats) s
         WHERE NOT EXISTS (
               SELECT 1 FROM seat_inventory_tw si
                WHERE si.trip_wagon = p_trip_wagon AND si.seat_no = s
                  AND (si.status = 'FREE' OR (si.status = 'HELD' AND si.hold_until < p_now)));
END $$;
