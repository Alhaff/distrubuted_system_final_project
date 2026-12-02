-- db/booking_functions.sql
-- SQL-функції Booking API (Р2). Застосовуються після contracts/schema.sql.
-- Файл ідемпотентний (CREATE OR REPLACE), його можна накочувати повторно.
--
-- Кожна функція працює з одним рейсом (p_trip_id), тож у Citus (S6) її можна
-- зробити distributed з colocate_with := 'seat_inventory' і виклик піде на worker цілим.
-- Час лише параметром p_now. Мітку DC для подій беремо з GUC uz.dc
-- (застосунок передає її в options з'єднання, без зайвого round trip).

-- ---------------------------------------------------------------------------
-- Подія outbox у JSON (events.md). event_id беремо з послідовності заздалегідь,
-- щоб він був і в payload.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION uz_outbox_put(
    p_trip_id  bigint,
    p_type     seat_event_type,
    p_wagon_no smallint,
    p_seats    smallint[],
    p_class    text,
    p_hold_id  uuid,
    p_reason   text,
    p_now      timestamptz
) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_eid bigint := nextval(pg_get_serial_sequence('outbox', 'event_id'));
BEGIN
    INSERT INTO outbox (trip_id, event_id, type, payload, content_type, created_at)
    VALUES (p_trip_id, v_eid, p_type,
            convert_to(json_build_object(
                'event_id', v_eid,
                'type', CASE p_type WHEN 'SeatHeld' THEN 'SEAT_HELD'
                                    WHEN 'SeatReleased' THEN 'SEAT_RELEASED'
                                    ELSE 'SEAT_SOLD' END,
                'trip_id', p_trip_id,
                'wagon_no', p_wagon_no,
                'seats', p_seats,
                'seat_class', p_class,
                'hold_id', p_hold_id,
                'reason', coalesce(p_reason, 'RELEASE_REASON_UNSPECIFIED'),
                'occurred_at_ms', (extract(epoch FROM p_now) * 1000)::bigint,
                'dc', coalesce(current_setting('uz.dc', true), '')
            )::text, 'UTF8'),
            'application/json', p_now);
END $$;

-- ---------------------------------------------------------------------------
-- book_hold: контракт у contracts/schema.sql. Один виклик = одна транзакція.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION book_hold(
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
    v_seats   smallint[];
    v_n       int;
    v_got     int;
    v_amount  numeric;
    v_class   text;
    v_takeover jsonb;
    v_expires timestamptz := p_now + p_ttl;
    r         record;
BEGIN
    SELECT array_agg(DISTINCT s ORDER BY s) INTO v_seats FROM unnest(p_seats) s;
    v_n := coalesce(cardinality(v_seats), 0);
    IF v_n NOT BETWEEN 1 AND 4 THEN
        RAISE EXCEPTION 'seats: 1..4 distinct' USING ERRCODE = '22023';
    END IF;

    -- Повтор запиту з тим самим Idempotency-Key
    RETURN QUERY
        SELECT 'REPLAY'::text, o.hold_id, o.order_id, h.expires_at, h.seats, o.amount_uah
          FROM orders o JOIN holds h ON h.trip_id = o.trip_id AND h.hold_id = o.hold_id
         WHERE o.trip_id = p_trip_id AND o.idempotency_key = p_idempotency_key;
    IF FOUND THEN RETURN; END IF;

    BEGIN  -- підблок = savepoint: при нестачі місць відкочуємо лише його
        WITH upd AS (
            UPDATE seat_inventory si
               SET status = 'HELD', hold_id = p_hold_id, hold_until = v_expires,
                   version = si.version + 1
             WHERE si.trip_id = p_trip_id AND si.wagon_no = p_wagon_no
               AND si.seat_no = ANY (v_seats)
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

        -- Перехоплені прострочені hold: спершу SeatReleased зі старим hold_id
        FOR r IN
            SELECT (e->>'h')::uuid AS old_hold,
                   array_agg((e->>'s')::smallint ORDER BY (e->>'s')::smallint) AS s
              FROM jsonb_array_elements(v_takeover) e GROUP BY 1
        LOOP
            UPDATE holds h SET status = 'EXPIRED'
             WHERE h.trip_id = p_trip_id AND h.hold_id = r.old_hold AND h.status = 'ACTIVE';
            PERFORM uz_outbox_put(p_trip_id, 'SeatReleased', p_wagon_no, r.s, v_class,
                                  r.old_hold, 'RELEASE_EXPIRED_TAKEOVER', p_now);
        END LOOP;

        INSERT INTO holds (trip_id, hold_id, user_id, wagon_no, seats, expires_at, status, created_at)
        VALUES (p_trip_id, p_hold_id, p_user_id, p_wagon_no, v_seats, v_expires, 'ACTIVE', p_now);

        INSERT INTO orders (trip_id, order_id, hold_id, user_id, idempotency_key, amount_uah,
                            status, created_at, updated_at)
        VALUES (p_trip_id, p_order_id, p_hold_id, p_user_id, p_idempotency_key, v_amount,
                'CREATED', p_now, p_now);

        PERFORM uz_outbox_put(p_trip_id, 'SeatHeld', p_wagon_no, v_seats, v_class,
                              p_hold_id, NULL, p_now);

        RETURN QUERY SELECT 'OK'::text, p_hold_id, p_order_id, v_expires, v_seats, v_amount;
        RETURN;
    EXCEPTION
        WHEN SQLSTATE 'UZ409' THEN
            NULL;  -- далі: розбір, які місця недоступні
        WHEN unique_violation THEN
            NULL;  -- паралельний запит з тим самим ключем встиг першим
    END;

    -- Паралельний дубль із тим самим ключем міг закомітитись, поки ми чекали row lock
    RETURN QUERY
        SELECT 'REPLAY'::text, o.hold_id, o.order_id, h.expires_at, h.seats, o.amount_uah
          FROM orders o JOIN holds h ON h.trip_id = o.trip_id AND h.hold_id = o.hold_id
         WHERE o.trip_id = p_trip_id AND o.idempotency_key = p_idempotency_key;
    IF FOUND THEN RETURN; END IF;

    RETURN QUERY
        SELECT 'SEAT_TAKEN'::text, NULL::uuid, NULL::uuid, NULL::timestamptz,
               coalesce(array_agg(s ORDER BY s), '{}')::smallint[], NULL::numeric
          FROM unnest(v_seats) s
         WHERE NOT EXISTS (
               SELECT 1 FROM seat_inventory si
                WHERE si.trip_id = p_trip_id AND si.wagon_no = p_wagon_no AND si.seat_no = s
                  AND (si.status = 'FREE' OR (si.status = 'HELD' AND si.hold_until < p_now)));
END $$;

-- ---------------------------------------------------------------------------
-- book_release: звільнити місця hold (скасування, відмова оплати, Hold Expirer).
-- Звільняє лише місця, де hold_id досі наш і статус HELD.
-- result: 'RELEASED' | 'ALREADY' (hold уже в p_hold_status) | 'NOT_ACTIVE' | 'NOT_FOUND'
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION book_release(
    p_trip_id      bigint,
    p_hold_id      uuid,
    p_hold_status  hold_status,     -- CANCELLED | EXPIRED
    p_order_status order_status,    -- EXPIRED | PAYMENT_FAILED
    p_reason       text,            -- RELEASE_CANCELLED | RELEASE_EXPIRED | RELEASE_PAYMENT_FAILED
    p_now          timestamptz
) RETURNS TABLE (result text, seats smallint[])
LANGUAGE plpgsql AS $$
DECLARE
    v_hold  holds%ROWTYPE;
    v_seats smallint[];
    v_class text;
BEGIN
    SELECT * INTO v_hold FROM holds h
     WHERE h.trip_id = p_trip_id AND h.hold_id = p_hold_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN QUERY SELECT 'NOT_FOUND'::text, NULL::smallint[]; RETURN;
    END IF;
    IF v_hold.status = p_hold_status THEN
        RETURN QUERY SELECT 'ALREADY'::text, v_hold.seats; RETURN;
    END IF;
    IF v_hold.status <> 'ACTIVE' THEN
        RETURN QUERY SELECT 'NOT_ACTIVE'::text, v_hold.seats; RETURN;
    END IF;

    WITH upd AS (
        UPDATE seat_inventory si
           SET status = 'FREE', hold_id = NULL, hold_until = NULL, version = si.version + 1
         WHERE si.trip_id = p_trip_id AND si.wagon_no = v_hold.wagon_no
           AND si.seat_no = ANY (v_hold.seats)
           AND si.status = 'HELD' AND si.hold_id = p_hold_id
        RETURNING si.seat_no, si.seat_class
    )
    SELECT array_agg(seat_no ORDER BY seat_no), min(seat_class) INTO v_seats, v_class FROM upd;

    UPDATE holds h SET status = p_hold_status
     WHERE h.trip_id = p_trip_id AND h.hold_id = p_hold_id;
    UPDATE orders o SET status = p_order_status, updated_at = p_now
     WHERE o.trip_id = p_trip_id AND o.hold_id = p_hold_id
       AND o.status IN ('CREATED', 'PAYMENT_PENDING');

    IF v_seats IS NOT NULL THEN
        PERFORM uz_outbox_put(p_trip_id, 'SeatReleased', v_hold.wagon_no, v_seats, v_class,
                              p_hold_id, p_reason, p_now);
    END IF;
    RETURN QUERY SELECT 'RELEASED'::text, coalesce(v_seats, '{}'::smallint[]);
END $$;

-- ---------------------------------------------------------------------------
-- book_confirm: після успішної оплати. Місця SOLD, квитки, SeatSold, одна транзакція.
-- Перевіряє hold_id на кожному місці: якщо місце вже забрали, нічого не змінює
-- і повертає HOLD_LOST (застосунок робить refund).
-- p_passengers: jsonb [{"seat_no": 14, "name": "..."}]
-- result: 'OK' | 'ALREADY' (уже TICKETED) | 'HOLD_LOST' | 'BAD_STATE'
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION book_confirm(
    p_trip_id    bigint,
    p_order_id   uuid,
    p_payment_id uuid,
    p_passengers jsonb,
    p_now        timestamptz
) RETURNS TABLE (
    result         text,
    ticket_id      uuid,
    wagon_no       smallint,
    seat_no        smallint,
    passenger_name text,
    price_uah      numeric,
    status         ticket_status
)
LANGUAGE plpgsql AS $$
DECLARE
    v_order orders%ROWTYPE;
    v_hold  holds%ROWTYPE;
    v_got   int;
    v_class text;
    v_left  smallint[];
BEGIN
    SELECT * INTO v_order FROM orders o
     WHERE o.trip_id = p_trip_id AND o.order_id = p_order_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN QUERY SELECT 'BAD_STATE'::text, NULL::uuid, NULL::smallint, NULL::smallint,
                            NULL::text, NULL::numeric, NULL::ticket_status;
        RETURN;
    END IF;
    IF v_order.status = 'TICKETED' THEN
        RETURN QUERY SELECT 'ALREADY'::text, t.ticket_id, t.wagon_no, t.seat_no, t.passenger_name,
                            t.price_uah, t.status
                       FROM tickets t WHERE t.trip_id = p_trip_id AND t.order_id = p_order_id
                      ORDER BY t.seat_no;
        RETURN;
    END IF;
    IF v_order.status NOT IN ('CREATED', 'PAYMENT_PENDING', 'PAID') THEN
        RETURN QUERY SELECT 'BAD_STATE'::text, NULL::uuid, NULL::smallint, NULL::smallint,
                            NULL::text, NULL::numeric, NULL::ticket_status;
        RETURN;
    END IF;

    SELECT * INTO v_hold FROM holds h
     WHERE h.trip_id = p_trip_id AND h.hold_id = v_order.hold_id;

    BEGIN  -- підблок = savepoint
        UPDATE seat_inventory si
           SET status = 'SOLD', hold_until = NULL, version = si.version + 1
         WHERE si.trip_id = p_trip_id AND si.wagon_no = v_hold.wagon_no
           AND si.seat_no = ANY (v_hold.seats)
           AND si.status = 'HELD' AND si.hold_id = v_hold.hold_id;
        GET DIAGNOSTICS v_got = ROW_COUNT;

        IF v_got < cardinality(v_hold.seats) THEN
            -- частину місць уже забрали: відкочуємо підблок разом із частковим UPDATE
            RAISE EXCEPTION USING ERRCODE = 'UZ410';
        END IF;

        SELECT min(si.seat_class) INTO v_class FROM seat_inventory si
         WHERE si.trip_id = p_trip_id AND si.wagon_no = v_hold.wagon_no AND si.seat_no = ANY (v_hold.seats);

        INSERT INTO tickets (trip_id, ticket_id, order_id, wagon_no, seat_no, passenger_name,
                             price_uah, status, created_at)
        SELECT p_trip_id, gen_random_uuid(), p_order_id, si.wagon_no, si.seat_no,
               coalesce((SELECT p->>'name' FROM jsonb_array_elements(p_passengers) p
                          WHERE (p->>'seat_no')::smallint = si.seat_no LIMIT 1), ''),
               si.price_uah, 'ACTIVE', p_now
          FROM seat_inventory si
         WHERE si.trip_id = p_trip_id AND si.wagon_no = v_hold.wagon_no AND si.seat_no = ANY (v_hold.seats);

        UPDATE holds h SET status = 'CONFIRMED' WHERE h.trip_id = p_trip_id AND h.hold_id = v_hold.hold_id;
        UPDATE orders o SET status = 'TICKETED', updated_at = p_now
         WHERE o.trip_id = p_trip_id AND o.order_id = p_order_id;
        UPDATE payments pm SET status = 'SUCCEEDED', updated_at = p_now
         WHERE pm.trip_id = p_trip_id AND pm.payment_id = p_payment_id;

        PERFORM uz_outbox_put(p_trip_id, 'SeatSold', v_hold.wagon_no, v_hold.seats, v_class,
                              v_hold.hold_id, NULL, p_now);
    EXCEPTION WHEN SQLSTATE 'UZ410' THEN
        -- Оплата пройшла, а місце пішло іншому: компенсація (refund робить застосунок)
        UPDATE holds h SET status = 'EXPIRED'
         WHERE h.trip_id = p_trip_id AND h.hold_id = v_hold.hold_id AND h.status = 'ACTIVE';
        UPDATE orders o SET status = 'REFUNDED', updated_at = p_now
         WHERE o.trip_id = p_trip_id AND o.order_id = p_order_id;
        UPDATE payments pm SET status = 'REFUNDED', updated_at = p_now
         WHERE pm.trip_id = p_trip_id AND pm.payment_id = p_payment_id;
        -- решту місць цього hold, які ще за ним, одразу звільняємо
        WITH upd AS (
            UPDATE seat_inventory si
               SET status = 'FREE', hold_id = NULL, hold_until = NULL, version = si.version + 1
             WHERE si.trip_id = p_trip_id AND si.wagon_no = v_hold.wagon_no
               AND si.seat_no = ANY (v_hold.seats)
               AND si.status = 'HELD' AND si.hold_id = v_hold.hold_id
            RETURNING si.seat_no, si.seat_class
        )
        SELECT array_agg(u.seat_no ORDER BY u.seat_no), min(u.seat_class) INTO v_left, v_class FROM upd u;
        IF v_left IS NOT NULL THEN
            PERFORM uz_outbox_put(p_trip_id, 'SeatReleased', v_hold.wagon_no, v_left, v_class,
                                  v_hold.hold_id, 'RELEASE_EXPIRED', p_now);
        END IF;
        RETURN QUERY SELECT 'HOLD_LOST'::text, NULL::uuid, NULL::smallint, NULL::smallint,
                            NULL::text, NULL::numeric, NULL::ticket_status;
        RETURN;
    END;

    RETURN QUERY SELECT 'OK'::text, t.ticket_id, t.wagon_no, t.seat_no, t.passenger_name,
                        t.price_uah, t.status
                   FROM tickets t WHERE t.trip_id = p_trip_id AND t.order_id = p_order_id
                  ORDER BY t.seat_no;
END $$;

-- ---------------------------------------------------------------------------
-- book_refund: повернення квитка (POST .../tickets/{ticket_id}/refund), один round trip.
-- Квиток REFUNDED, місце FREE (лише якщо воно ще SOLD), SeatReleased RELEASE_REFUND з hold_id
-- замовлення. Коли в замовленні не лишилось ACTIVE квитків: замовлення і платіж REFUNDED
-- (у payment_status немає часткового повернення). Грошей не рухаємо: у Payment Mock немає refund.
-- result: 'OK' | 'ALREADY' (квиток уже REFUNDED) | 'NOT_FOUND'
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION book_refund(
    p_trip_id   bigint,
    p_ticket_id uuid,
    p_now       timestamptz
) RETURNS TABLE (
    result         text,
    ticket_id      uuid,
    wagon_no       smallint,
    seat_no        smallint,
    passenger_name text,
    price_uah      numeric,
    status         ticket_status
)
LANGUAGE plpgsql AS $$
DECLARE
    v_t     tickets%ROWTYPE;
    v_hold  uuid;
    v_class text;
BEGIN
    SELECT * INTO v_t FROM tickets t
     WHERE t.trip_id = p_trip_id AND t.ticket_id = p_ticket_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN QUERY SELECT 'NOT_FOUND'::text, NULL::uuid, NULL::smallint, NULL::smallint,
                            NULL::text, NULL::numeric, NULL::ticket_status;
        RETURN;
    END IF;
    IF v_t.status = 'REFUNDED' THEN
        RETURN QUERY SELECT 'ALREADY'::text, v_t.ticket_id, v_t.wagon_no, v_t.seat_no,
                            v_t.passenger_name, v_t.price_uah, v_t.status;
        RETURN;
    END IF;

    UPDATE tickets t SET status = 'REFUNDED'
     WHERE t.trip_id = p_trip_id AND t.ticket_id = p_ticket_id;

    UPDATE seat_inventory si
       SET status = 'FREE', hold_id = NULL, hold_until = NULL, version = si.version + 1
     WHERE si.trip_id = p_trip_id AND si.wagon_no = v_t.wagon_no AND si.seat_no = v_t.seat_no
       AND si.status = 'SOLD'
    RETURNING si.seat_class INTO v_class;

    SELECT o.hold_id INTO v_hold FROM orders o
     WHERE o.trip_id = p_trip_id AND o.order_id = v_t.order_id;

    IF NOT EXISTS (SELECT 1 FROM tickets t
                    WHERE t.trip_id = p_trip_id AND t.order_id = v_t.order_id AND t.status = 'ACTIVE') THEN
        UPDATE orders o SET status = 'REFUNDED', updated_at = p_now
         WHERE o.trip_id = p_trip_id AND o.order_id = v_t.order_id;
        UPDATE payments pm SET status = 'REFUNDED', updated_at = p_now
         WHERE pm.trip_id = p_trip_id AND pm.order_id = v_t.order_id AND pm.status = 'SUCCEEDED';
    END IF;

    IF v_class IS NOT NULL THEN
        PERFORM uz_outbox_put(p_trip_id, 'SeatReleased', v_t.wagon_no, ARRAY[v_t.seat_no], v_class,
                              v_hold, 'RELEASE_REFUND', p_now);
    END IF;

    RETURN QUERY SELECT 'OK'::text, v_t.ticket_id, v_t.wagon_no, v_t.seat_no, v_t.passenger_name,
                        v_t.price_uah, 'REFUNDED'::ticket_status;
END $$;
