-- db/citus_distribute.sql
-- Розподілені функції Citus (S6). Після contracts/schema.sql, db/booking_functions.sql, db/trip_wagon.sql.
-- Виклик функції з розподільчим аргументом Citus делегує на вузол шарда цілим: один round trip
-- від coordinator до worker-а, усі оператори всередині виконуються локально на шарді.
-- Повторний виклик create_distributed_function безпечний. На PostgreSQL без Citus нічого не робить.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'citus') THEN
        RETURN;
    END IF;
    -- допоміжні без розподільчого аргументу: лише щоб функції точно були на всіх вузлах
    PERFORM create_distributed_function('uz_outbox_put(bigint, seat_event_type, smallint, smallint[], text, uuid, text, timestamptz)');
    PERFORM create_distributed_function('uz_outbox_tw_put(bigint, bigint, seat_event_type, smallint, smallint[], text, uuid, text, timestamptz)');

    PERFORM create_distributed_function(
        'book_hold(bigint, smallint, smallint[], bigint, uuid, uuid, text, timestamptz, interval)',
        'p_trip_id', colocate_with := 'seat_inventory');
    PERFORM create_distributed_function(
        'book_release(bigint, uuid, hold_status, order_status, text, timestamptz)',
        'p_trip_id', colocate_with := 'seat_inventory');
    PERFORM create_distributed_function(
        'book_confirm(bigint, uuid, uuid, jsonb, timestamptz)',
        'p_trip_id', colocate_with := 'seat_inventory');
    PERFORM create_distributed_function(
        'book_refund(bigint, uuid, timestamptz)',
        'p_trip_id', colocate_with := 'seat_inventory');
    PERFORM create_distributed_function(
        'book_hold_tw(bigint, bigint, smallint, smallint[], bigint, uuid, uuid, text, timestamptz, interval)',
        'p_trip_wagon', colocate_with := 'seat_inventory_tw');
END $$;
