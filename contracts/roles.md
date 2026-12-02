# Ролі, DC і схема портів

Власник: Р4. Пояснення підходу: ARCHITECTURE.md розділ 10.1, helper.md.

## Принципи

- Роль = окремий compose-файл `deploy/roles/<role>.yml`. Нова роль = новий файл, не сервіс у чужому файлі.
- DC = окремий compose-проєкт: `podman-compose -p dc-a --env-file deploy/hosts/dc-a.env -f deploy/roles/edge.yml -f ...`.
  Мережа проєкту своя (`dc-a_dc`), між DC лише адреса хоста + опублікований порт.
- Сервіс іншої ролі знаходимо лише за адресою з `.env` (`HOST:PORT`), навіть якщо він у тому самому проєкті.
  Ім'я контейнера допустиме лише всередині однієї ролі (наприклад, nginx і його upstream у ролі edge).
- Адреси, що зберігаються в даних (MongoDB rs0, Redpanda `advertised_kafka_addr`, Citus `pg_dist_node`), теж `HOST:PORT` з `.env`.
- Опубліковані порти лише > 1024 (rootless Podman).

## Ролі

| Роль | Файл | Що всередині | Власник |
|---|---|---|---|
| edge | `edge.yml` | nginx, Router (S10), Admission, Redis, Search API ×2, Booking API ×3 | Р4 (файл), Р1, Р2, Р3 (сервіси) |
| coord | `coord.yml` | Citus coordinator (primary) | Р2 / Р4 |
| coord-standby | `coord-standby.yml` | hot standby coordinator | Р4 |
| shard-primary | `shard-primary.yml` | Citus worker (primary шарда) | Р2 / Р4 |
| shard-standby | `shard-standby.yml` | hot standby worker | Р4 |
| mongo | `mongo.yml` | член rs0 і mongodb_exporter (S11) | Р3 |
| mongo-arbiter | `mongo-arbiter.yml` | arbiter rs0 (лише для 2 DC) | Р3 |
| events | `events.yml` | Redpanda, Outbox Relay, Availability Projector | Р3 |
| services | `services.yml` | Payment Mock, Hold Expirer | Р4 |
| obs | `obs.yml` | Prometheus (один на систему, targets усіх DC з file_sd, S11), Grafana, postgres_exporter у режимі multi-target (усі PG) | Р4 |
| hostmon | `hostmon.yml` | prometheus-podman-exporter: CPU, пам'ять, стан контейнерів хоста (S11). Один на фізичний хост: `plan.py` дає роль першому DC кожного `host`, в інвентарі не задається | Р4 |
| load | `load.yml` | k6 | Р1 |

Існують (S9): `edge.yml`, `coord.yml` (з одноразовим `coord-init`), `coord-standby.yml`, `shard-primary.yml`, `shard-standby.yml`, `mongo.yml`, `mongo-arbiter.yml`, `events.yml` (з одноразовим `redpanda-init`), `services.yml`, `obs.yml`, `hostmon.yml` (S11), `load.yml`. Тимчасову `edge-stub.yml` видалено в S8: `edge` стоїть у кожному DC з БД.

## Схема портів

Порт = `<префікс DC><4 цифри ролі>`. Префікс: dc-a `1`, dc-b `2`, dc-c `3`. Порти всередині контейнера можуть бути стандартними, публікується лише цей.

| Що | Змінна в `.env` | Суфікс | dc-a | dc-b | dc-c |
|---|---|---|---|---|---|
| nginx (edge) | `EDGE_PORT` | 8080 | 18080 | 28080 | 38080 |
| Admission | `ADMISSION_PORT` | 8010 | 18010 | 28010 | 38010 |
| Search API | `SEARCH_PORT` | 8020 | 18020 | 28020 | 38020 |
| Booking API | `BOOKING_PORT` | 8030 | 18030 | 28030 | 38030 |
| Payment Mock | `PAYMENT_PORT` | 8040 | 18040 | 28040 | 38040 |
| Hold Expirer (`/metrics`) | `EXPIRER_PORT` | 8050 | 18050 | 28050 | 38050 |
| Outbox Relay (`/metrics`) | `RELAY_PORT` | 8060 | 18060 | 28060 | 38060 |
| Availability Projector (`/metrics`) | `PROJECTOR_PORT` | 8070 | 18070 | 28070 | 38070 |
| Router (`/metrics`, `/routes`, S10) | `ROUTER_PORT` | 8090 | 18090 | 28090 | 38090 |
| Redis | `REDIS_PORT` | 6379 | 16379 | 26379 | 36379 |
| PostgreSQL coordinator або його standby | `PG_COORD_PORT` | 5432 | 15432 | 25432 | 35432 |
| PostgreSQL shard primary | `PG_SHARD_PRIMARY_PORT` | 5433 | 15433 | 25433 | 35433 |
| PostgreSQL shard standby | `PG_SHARD_STANDBY_PORT` | 5434 | 15434 | 25434 | 35434 |
| MongoDB | `MONGO_PORT` | 7017 | 17017 | 27017 | 37017 |
| MongoDB arbiter | `MONGO_ARBITER_PORT` | 7018 | 17018 | 27018 | 37018 |
| Redpanda Kafka API | `KAFKA_PORT` | 9092 | 19092 | 29092 | 39092 |
| Redpanda Admin | `KAFKA_ADMIN_PORT` | 9644 | 19644 | 29644 | 39644 |
| Prometheus | `PROMETHEUS_PORT` | 9090 | 19090 | 29090 | 39090 |
| Grafana | `GRAFANA_PORT` | 3000 | 13000 | 23000 | 33000 |
| postgres_exporter (лише в DC з obs, multi-target `/probe`) | `PG_EXPORTER_PORT` | 9187 | 19187 | 29187 | 39187 |
| mongodb_exporter (роль mongo) | `MONGO_EXPORTER_PORT` | 9216 | 19216 | 29216 | 39216 |
| prometheus-podman-exporter (роль hostmon, S11) | `CONTAINER_EXPORTER_PORT` | 9882 | 19882 | 29882 | 39882 |

Порти з префіксом 3 і більше лежать в ефемерному діапазоні Linux (32768-60999): на хості такого DC їх резервує `net.ipv4.ip_local_reserved_ports` (рядок друкує `deploy/check_host.sh`), інакше вихідне з'єднання може зайняти порт до старту контейнера (S11).

Coordinator і його standby ніколи не стоять в одному DC, тому ділять суфікс 5432. Так само на одному DC не більше одного shard primary і одного shard standby (правила розкладки в ARCHITECTURE.md 10.3).

## `.env` кожного DC (`deploy/hosts/<dc>.env`, генерує `deploy/plan.py`)

```
DC_NAME=dc-a
DC_PREFIX=1
HOST_ADDR=host.containers.internal   # як інші DC і контейнери бачать цей хост
ROLES=edge                           # список role-файлів цього DC
EDGE_PORT=18080                      # власні порти, усі з таблиці вище
...
DCS=dc-a,dc-b,dc-c
DC_A_HOST=host.containers.internal   # хост кожного DC
DC_A_EDGE_ADDR=host.containers.internal:18080   # <DC>_<ЩО>_ADDR для кожного DC і кожного порту
...
REDIS_QUEUE_ADDR=host.containers.internal:16379 # Redis спільної черги (з S6)
ADMISSION_SECRET=...                            # ключ HMAC токенів допуску, однаковий у всіх DC (з S6)
COORD_ADDR=host.containers.internal:35432       # адреси за розкладкою ролей (з S7, S8), список нижче
...
BOOKING_DB_ADDR=host.containers.internal:15433  # лише для цього DC
SHARD_STANDBY_UPSTREAM_ADDR=host.containers.internal:25433   # лише в DC з shard-standby
```

`REDIS_QUEUE_ADDR` і `ADMISSION_SECRET` `plan.py` пише з S6: Redis черги належить DC `queue_dc` з інвентаря, інакше першому DC з роллю `edge`; секрет береться зі змінної оточення `ADMISSION_SECRET` під час запуску `plan.py`, інакше з `admission_secret` інвентаря, інакше локальний ключ розробки. На всіх хостах секрет має бути однаковий.
З S7 `plan.py` пише й адреси Citus: `COORD_ADDR` (DC з роллю `coord`), `SHARD_<N>_PRIMARY_ADDR` (DC з роллю `shard-primary` у порядку інвентаря, N з 1) і `BOOKING_DB_ADDR` (таблиця нижче).
З S8 `plan.py` розкладає ролі сам (ARCHITECTURE.md 10.3, інвентар нижче) і пише решту адрес, які залежать від розкладки:

| Змінна | Де | Що |
|---|---|---|
| `COORD_STANDBY_ADDR` | усі DC | standby coordinator (для ручного promote) |
| `SHARD_<N>_STANDBY_ADDR` | усі DC | standby шарда N |
| `SHARD_STANDBY_UPSTREAM_ADDR` | лише DC з `shard-standby` | primary, за яким іде standby цього DC (`shard-standby.yml`) |
| `MONGO_RS_MEMBERS` | усі DC | члени rs0 з даними, `host:port,...`; перший ініціалізує rs0 |
| `MONGO_ARBITER_ADDR` | усі DC, якщо є arbiter | arbiter rs0 (2 DC з БД + клієнт) |
| `KAFKA_ADDR` | усі DC | Redpanda (DC з роллю `events`) |
| `PAYMENT_ADDR` | усі DC | Payment Mock (DC з роллю `services`) |
| `EDGE_REDIS_ADDRS` | усі DC | Redis кожного DC з роллю `edge`, `host:port,...` (S9): Projector чистить у них кеш наявності Search API |

Після `tools/failover.sh` `.env` не змінюється: поточний primary шарда беремо з `pg_dist_node` coordinator-а (Router S10 теж), а пара `SHARD_<N>_PRIMARY_ADDR` / `SHARD_<N>_STANDBY_ADDR` лише каже, між якими адресами шард перемикається.

## Змінні оточення сервісів

`.env` DC (розділ вище) описує, що є де. Сервіс натомість читає узагальнені змінні (`PG_ADDR`, `REDIS_ADDR`, `KAFKA_ADDR`), а role-файл заповнює їх з `.env`, наприклад `PG_ADDR: ${BOOKING_DB_ADDR}`, `REDIS_ADDR: ${HOST_ADDR}:${REDIS_PORT}`. Так код не знає ні про DC, ні про розкладку.
Значення за замовчуванням нижче - це значення в коді. Експериментальні перемикачі задає скрипт `experiments/E<N>.sh` через override-файл або env, role-файли для цього не змінюються.

### Спільні

| Змінна | Хто читає | За замовчуванням | Що |
|---|---|---|---|
| `DC_NAME` | усі сервіси | `local` | мітка `dc` у метриках і подіях |
| `PG_USER`, `PG_PASSWORD`, `PG_DB` | усі, хто ходить у PG | `uz` | облікові дані PostgreSQL / Citus |
| `MONGO_RS_MEMBERS` | Search API, Projector, Booking API (`INVENTORY_BACKEND=mongo`), seed | - | `host:port,host:port,...` членів rs0; role-файл ставить `${MONGO_RS_MEMBERS}` з `.env` (S8) |
| `MONGO_DB` | Search API, Projector, Booking API (`INVENTORY_BACKEND=mongo`), seed | `uz` | база MongoDB; тести Search API беруть `uz_test` |
| `MONGO_DIRECT` | Search API, Projector, Booking API (`INVENTORY_BACKEND=mongo`), seed | `0` (сервіси), `1` (seed) | `1` = `directConnection` до одного члена rs0 (з хоста, де `host.containers.internal` не резолвиться), `0` = `replicaSet=rs0` |
| `REDIS_ADDR` | Search API, Projector, Admission | - | локальний Redis DC, `HOST_ADDR:REDIS_PORT`; у Projector кома-список, role-файл ставить `${EDGE_REDIS_ADDRS}` (S9) |
| `KAFKA_ADDR` | Outbox Relay, Projector | - | Redpanda з `.env` (генерує `plan.py`) |

### Адреси PostgreSQL, які генерує `plan.py`

| Змінна в `.env` | Що |
|---|---|
| `COORD_ADDR` | поточний primary coordinator |
| `SHARD_<N>_PRIMARY_ADDR`, `SHARD_<N>_STANDBY_ADDR` | primary і standby кожного шарда |
| `BOOKING_DB_ADDR` | куди ходить Booking API цього DC. Рішення S7: worker свого DC (`SHARD_<N>_PRIMARY_ADDR` цього DC), а для DC без `shard-primary` `COORD_ADDR`. "Query from any node" (ARCHITECTURE.md 10.4) перевірено: з worker-а виклик функції для шарда на цьому worker-і виконується локально, для шарда на іншому делегується однією командою; через coordinator завжди +1 перехід. DDL лише через `COORD_ADDR` |

### Booking API (Р2)

| Змінна | За замовчуванням | Що |
|---|---|---|
| `PG_ADDR` | `localhost:15432` | БД; role-файл ставить `${BOOKING_DB_ADDR}` |
| `POOL_MIN`, `POOL_MAX` | `2`, `20` | пул psycopg |
| `HOLD_TTL_S` | `600` | тривалість hold |
| `PAYMENT_STUB` | `1` | `1` вбудована заглушка, `0` Payment Mock |
| `PAYMENT_ADDR` | `localhost:18040` | Payment Mock; role-файл ставить `${PAYMENT_ADDR}` з `.env` (S8: Payment Mock може бути в іншому DC) |
| `PAYMENT_TIMEOUT_S` | `2` | таймаут одного виклику Payment Mock |
| `PAYMENT_ATTEMPTS` | `3` | спроб з тим самим `Idempotency-Key` |
| `PG_SYNC` | `on` | лише мітка `sync` для `booking_confirm_seconds` (E5); виставляє скрипт експерименту разом з `set_sync.sh` |
| `INVENTORY_BACKEND` | `pg` | `pg` / `mongo` (E3) |
| `INVENTORY_KEY` | `trip_id` | `trip_id` / `trip_wagon`: таблиця `seat_inventory` або `seat_inventory_tw` (E4) |

### Payment Mock (Р4)

| Змінна | За замовчуванням | Що |
|---|---|---|
| `PAYMENT_DELAY_MIN_MS`, `PAYMENT_DELAY_MAX_MS` | `100`, `800` | рівномірна затримка відповіді |
| `PAYMENT_FAIL_RATE` | `0.10` | частка відмов (`FAILED`) |
| `PAYMENT_TIMEOUT_RATE` | `0.05` | частка таймаутів |
| `PAYMENT_HANG_S` | `5` | скільки чекає "таймаут"; має бути більше за `PAYMENT_TIMEOUT_S` Booking API |

Для E2: обидві затримки `0`, обидві частки `0`.

### Hold Expirer (Р4)

| Змінна | За замовчуванням | Що |
|---|---|---|
| `PG_ADDR` | - | `${COORD_ADDR}` |
| `HOLD_EXPIRER_INTERVAL_S` | `1` | період циклу |
| `HOLD_EXPIRER_BATCH` | `500` | holds за один цикл |

### Admission (Р1) і nginx

| Змінна | Хто | За замовчуванням | Що |
|---|---|---|---|
| `QUEUE_MODE` | Admission | `global` | `global` (один Redis `REDIS_QUEUE_ADDR`) / `per-dc` (локальний `REDIS_ADDR`) |
| `REDIS_QUEUE_ADDR` | Admission | - | Redis спільної черги з `.env` (генерує `plan.py` з S6) |
| `ADMIT_RATE` | Admission | `100` | користувачів/с на всю систему; у `per-dc` ділиться на кількість DC з `DCS` |
| `ADMISSION_SECRET` | Admission | - | ключ HMAC, однаковий у всіх DC; у `.env` його пише `plan.py` |
| `ADMISSION_TOKEN_TTL_S` | Admission | `900` | TTL токена |
| `ADMISSION` | nginx, k6 | `on` | `off` вимикає `auth_request` (E3, E4) і чергу в k6 |

### Router і trip-aware routing (Р1, S10)

Router у ролі `edge` отримує весь `.env` свого DC (`env_file`): DC вузла Citus шукає за HOST:порт серед усіх `DC_<X>_*_ADDR`, `EDGE_ADDR` інших DC бере для upstream nginx.

| Змінна | Хто | За замовчуванням | Що |
|---|---|---|---|
| `COORD_ADDR`, `BOOKING_DB_ADDR` | Router | з `.env` | звідки читати метадані Citus; `BOOKING_DB_ADDR` (worker свого DC) запасний |
| `ROUTER_INTERVAL_S` | Router | `5` | період оновлення таблиці "рейс, вузол, DC" |
| `ROUTER_TRIPS_REFRESH_S` | Router | `60` | як часто перечитувати список рейсів (`DISTINCT trip_id`) |
| `ROUTES_DIR` | Router | `/routes` | том, спільний з nginx (`/etc/nginx/routes`): `trips.map`, `upstreams.conf` |
| `ROUTES_WATCH_S` | nginx | `1` | період перевірки файлів таблиці; `nginx -s reload` лише при зміні |

Заголовки: nginx DC, що пересилає hold / оплату в DC шарда, ставить `X-Routed-From: <DC_NAME>`; запит з цим заголовком завжди обслуговує локальний Booking API (без циклу). nginx бере адресу клієнта з `X-Forwarded-For` від приватних мереж і Tailscale (`real_ip`), тож `limit_req` рахує клієнта, а не nginx іншого DC чи генератор.

### Search API, події (Р3)

| Змінна | Хто | За замовчуванням | Що |
|---|---|---|---|
| `SEARCH_CACHE_TTL_S` | Search API | `1` | TTL кешу наявності в Redis |
| `PG_ADDR` | Outbox Relay | - | `${COORD_ADDR}` |
| `RELAY_BATCH` | Outbox Relay | `500` | подій за один цикл (сума `LIMIT` по рейсах) |
| `RELAY_POLL_S` | Outbox Relay | `0.2` | пауза, коли публікувати нічого |
| `PROJECTOR_BATCH` | Availability Projector | `500` | повідомлень за одну пачку (один `bulk_write` і commit offset) |
| `MONGO_RS_AUTO` | роль `mongo` (healthcheck) | `1` | `1` = PRIMARY сам додає відсутніх членів `MONGO_RS_MEMBERS` і arbiter; `0` вимикає (щоб `tools/mongo_rs.sh remove` не відкотився) |
| `SEED` | `data/seed.py` | `42` | детермінованість (dataset.md) |
| `START_DATE` | `data/seed.py` | завтра | день 0 рейсів |

### k6 (Р1)

| Змінна | За замовчуванням | Що |
|---|---|---|
| `BASE` | `http://${HOST_ADDR}:${EDGE_PORT}` | точка входу (для `regions.js` по одній на DC) |
| `DCS` | з `.env` | список DC для `regions.js` |
| `RATE`, `DURATION` | залежить від сценарію | arrival-rate і тривалість |
| `HOT_TRIPS` | `129,229,329,429,529` | гарячі рейси (dataset.md) |
| `FORMAT` | `json` | `json` / `proto` (E2) |
| `ADMISSION` | `on` | див. вище |
| `FOREIGN_SHARE` | `0` | частка запитів до рейсів, чий шард в іншому DC (`regions.js`, E5) |
| `SALE_ID` | нова на кожен прогін (`smoke-<ms>`) | черга допуску, в яку стають VU при `ADMISSION=on` |
| `RAMP` | `15s` (`open_sale`), `10s` (`read_only`) | розгін ramping-arrival-rate до `RATE`, входить у `DURATION` |
| `PRE_VUS`, `MAX_VUS` | залежить від сценарію (`open_sale`: `min(2·RATE, 400)`, `min(5·RATE, 1000)`) | межі VU; при нестачі k6 рахує `dropped_iterations` |
| `QUEUE_MAX_WAIT_S` | `60` | скільки користувач чекає допуску, потім `admission_rejected` |
| `HOLD_ATTEMPTS` | `3` | спроб hold, після 409 інші вільні місця зі схеми вагона |
| `TRIPS_PER_DC` | `20` | рейсів кожного DC шарда у `regions.js` (без гарячих) |
| `BASES` | - | `regions.js`: перевизначення точок входу `dc-a=http://...,dc-b=...`, інакше `DC_<X>_EDGE_ADDR` з `.env` |
| `ROUTER_ADDR` | `DC_<DC_NAME>_ROUTER_ADDR` | `regions.js`: звідки взяти `/routes` (DC шарда кожного рейсу) |

Лог квитків (S10): сценарії з покупкою пишуть у `--console-output` (`results/<сценарій>/k6.log`) рядки `RUN_START <ms> trips=...`, `RUN_END <ms>`, `PAY_START <trip> <order>`, `TICKET <trip> <ticket> <order>`, `PAY_END <trip> <order> status=402|410`, `PAY_UNKNOWN <trip> <order> status=`. `tools/invariant_checker.py --k6-log` звіряє їх з `tickets` в обидва боки.

Нова змінна = рядок у цій таблиці в тому самому PR, що й код.

## Інвентар (`deploy/inventory.local.yml`, `deploy/inventory.yml`)

```yaml
dcs:
  - name: dc-a
    host: host.containers.internal   # локально; на ноутбуках адреса Tailscale 100.x.y.z
    port_prefix: 1
    db: true                         # необов'язково, за замовчуванням true; false = клієнт (k6, arbiter Mongo), без БД і edge
    roles: [edge]                    # необов'язково: явний список у всіх DC або в жодному; без нього ролі розкладає plan.py (S8)
    standby_of: dc-b                 # необов'язково, лише з явними roles і shard-standby: за чиїм primary іде standby
queue_dc: dc-a                       # необов'язково: DC з Redis спільної черги (REDIS_QUEUE_ADDR); за замовчуванням перший DC з роллю edge
admission_secret: ...                # необов'язково: ключ HMAC; змінна оточення ADMISSION_SECRET під час plan.py має пріоритет
```

Перевірка правил розкладки: `python3 deploy/plan.py <інвентар> --check` (або `make plan-check`), таблиця "DC: ролі, порти": `--table`. Приклад для 4 ноутбуків: `deploy/inventory.example.yml`.
