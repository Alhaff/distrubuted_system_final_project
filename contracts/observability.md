# Метрики і порти спостереження

Власник: Р4. Порти: `roles.md`. Збирає один Prometheus ролі obs (S11): targets усіх DC у `deploy/hosts/prometheus/*.json` (генерує `deploy/plan.py`), мітка `dc` у кожного target. Кожен HTTP-сервіс віддає `GET /metrics` (формат Prometheus) і `GET /healthz` на своєму порту.

## Загальні правила

- Префікс метрики = сервіс: `booking_`, `search_`, `admission_`, `payment_`, `expirer_`, `relay_`, `projector_`, `router_`.
- Обов'язкова мітка `dc` (значення `DC_NAME` з `.env`). Prometheus додає `instance` і `job` сам.
- Тривалості в секундах (`_seconds`, histogram), лічильники з `_total`.
- Бакети histogram для HTTP і БД: `0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5`.
- Мітки з малою кардинальністю: ніколи `trip_id`, `user_id`, `hold_id` у мітках.

## Спільні для всіх HTTP-сервісів

| Метрика | Тип | Мітки | Що |
|---|---|---|---|
| `http_requests_total` | counter | `dc, service, route, method, code` | `route` = шаблон шляху (`/api/booking/trips/{trip_id}/holds`) |
| `http_request_seconds` | histogram | `dc, service, route, method` | повний час обробки |
| `http_request_bytes` | histogram | `dc, service, route, format` | розмір тіла запиту, `format` = `json` / `proto` (E2) |

## Booking API (Р2)

| Метрика | Тип | Мітки | Що |
|---|---|---|---|
| `booking_hold_total` | counter | `dc, result` | `result` = `ok`, `replay`, `seat_taken`, `shard_unavailable`, `error` |
| `booking_hold_seconds` | histogram | `dc, result` | час `book_hold` разом з round trip до БД |
| `booking_pay_total` | counter | `dc, result` | `ticketed`, `payment_failed`, `hold_expired`, `refunded_late`, `error` |
| `booking_pay_seconds` | histogram | `dc` | оплата + confirm |
| `booking_confirm_seconds` | histogram | `dc, sync` | лише транзакція confirm, `sync` = `on` / `off` (E5) |
| `booking_payment_retries_total` | counter | `dc` | ретраї до Payment Mock з тим самим ключем |
| `booking_db_pool_in_use` | gauge | `dc` | зайняті з'єднання пулу |
| `booking_refund_total` | counter | `dc, result` | повернення квитків: `ok`, `already`, `not_found` |

## Admission (Р1)

| Метрика | Тип | Мітки | Що |
|---|---|---|---|
| `admission_queue_length` | gauge | `dc, sale_id` | розмір черги |
| `admission_admitted_total` | counter | `dc, sale_id` | допущені користувачі (приріст `admitted`, рахує лише лідер циклу), а не кожна відповідь status з токеном |
| `admission_check_total` | counter | `dc, result` | `auth_request`: `ok`, `missing`, `invalid`, `expired` |
| `admission_admit_rate` | gauge | `dc` | поточний `ADMIT_RATE` (з урахуванням `QUEUE_MODE`) |

## Router (Р1, S10)

| Метрика | Тип | Мітки | Що |
|---|---|---|---|
| `router_refresh_total` | counter | `dc, result` | цикли оновлення таблиці, `result` = `ok`, `error` (таблиця лишається попередня) |
| `router_refresh_seconds` | histogram | `dc` | один цикл (запит до метаданих Citus і запис файлів) |
| `router_map_changes_total` | counter | `dc` | скільки разів переписано файли для nginx (= `nginx -s reload`) |
| `router_trips` | gauge | `dc, target_dc` | рейсів у таблиці за DC primary шарда |
| `router_unknown_nodes` | gauge | `dc` | вузли Citus, яких немає серед `DC_<X>_*_ADDR` (їх рейси на локальний Booking API) |
| `router_last_change_timestamp_seconds` | gauge | `dc` | час останньої зміни таблиці |

## Search API (Р3)

| Метрика | Тип | Мітки | Що |
|---|---|---|---|
| `search_cache_total` | counter | `dc, result` | `hit`, `miss` (Redis) |
| `search_mongo_seconds` | histogram | `dc, op` | `op` = `search`, `trip`, `seats` |

## Події (Р3)

| Метрика | Тип | Мітки | Що |
|---|---|---|---|
| `relay_published_total` | counter | `dc` | опубліковано подій |
| `relay_batch_seconds` | histogram | `dc` | один цикл SELECT, produce, UPDATE |
| `relay_outbox_backlog` | gauge | `dc` | неопубліковані рядки outbox |
| `projector_applied_total` | counter | `dc, type, result` | `result` = `applied`, `duplicate`, `unknown_trip` (немає документа availability, напр. тестові рейси Booking API; документ не створюється) |
| `projector_lag_seconds` | histogram | `dc` | `now - occurred_at_ms` у момент застосування |
| `projector_consumer_lag` | gauge | `dc, partition` | відставання в повідомленнях |
| `relay_errors_total` | counter | `dc, kind` | помилки циклу Relay, `kind` = `pg`, `kafka` |
| `projector_errors_total` | counter | `dc, kind` | помилки Projector, `kind` = `mongo`, `kafka`, `decode`, `redis` |
| `projector_batch_seconds` | histogram | `dc` | запис пачки в Mongo з інвалідацією кешу |

## Фонові процеси і Payment Mock (Р4)

| Метрика | Тип | Мітки | Що |
|---|---|---|---|
| `expirer_released_seats_total` | counter | `dc` | звільнено місць |
| `expirer_cycle_seconds` | histogram | `dc` | один прохід |
| `payment_requests_total` | counter | `dc, result` | `succeeded`, `failed`, `timeout`, `replay` |

## nginx і інфраструктура

| Джерело | Метрики |
|---|---|
| nginx | лог у JSON з полями `dc`, `route`, `status`, `request_time`, `upstream_addr`, `routed_to_dc` (DC, де виконається запит Booking API; порожнє для інших маршрутів і вже пересланих), `routed_from` (`X-Routed-From`, S10); RPS і коди рахує Prometheus з `http_requests_total` сервісів, `429` від `limit_req` видно в лозі nginx (і в `nginx_*` exporter, якщо додамо) |
| postgres_exporter | `pg_replication_lag_seconds` (на standby; 0, якщо весь отриманий WAL відтворено), `pg_replication_is_replica`, `pg_up`, `pg_stat_activity_count`, стандартні `pg_*`; мітки `dc`, `pg_role` (`coord`, `coord-standby`, `shard-<N>-primary`, `shard-<N>-standby`), `instance` = `host:port/uz` |
| mongodb_exporter (percona 0.47) | `mongodb_myState` (1 PRIMARY, 2 SECONDARY), `mongodb_members_state`, `mongodb_members_health`, `mongodb_members_optimeDate` (мітки `member_idx`, `member_state`; лаг secondary = max optimeDate мінус його optimeDate) |
| Redpanda | вбудований `/public_metrics` на порту Admin |
| prometheus-podman-exporter (роль hostmon) | `podman_container_cpu_seconds_total`, `podman_container_mem_usage_bytes`, `podman_container_state`, `podman_container_health`, мережа і диск; мітки `name`, `image` і `dc` (з імені контейнера `<dc>_<сервіс>_<n>`) |

## Дашборд Grafana (мінімум)

RPS за `dc` і `route`; p95 / p99 `http_request_seconds`; помилки за кодом (`409`, `410`, `429`, `503`); `admission_queue_length`; `pg_replication_lag_seconds`; `projector_lag_seconds` p95; `booking_hold_total` за `result`; CPU і пам'ять контейнерів за `dc`.

Реалізація (S11): `infra/grafana/dashboards/uz.json`, uid `uz-main`, `GRAFANA_PORT` DC з obs; анотації з тегом `chaos` ставить `tools/chaos.sh`.
