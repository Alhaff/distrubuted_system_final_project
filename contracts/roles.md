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
| edge | `edge.yml` | nginx, Admission, Redis, Search API ×2, Booking API ×3 | Р4 (файл), Р1, Р2, Р3 (сервіси) |
| coord | `coord.yml` | Citus coordinator (primary) | Р2 / Р4 |
| coord-standby | `coord-standby.yml` | hot standby coordinator | Р4 |
| shard-primary | `shard-primary.yml` | Citus worker (primary шарда) | Р2 / Р4 |
| shard-standby | `shard-standby.yml` | hot standby worker | Р4 |
| mongo | `mongo.yml` | член rs0 | Р3 |
| mongo-arbiter | `mongo-arbiter.yml` | arbiter rs0 (лише для 2 DC) | Р3 |
| events | `events.yml` | Redpanda, Outbox Relay, Availability Projector | Р3 |
| services | `services.yml` | Payment Mock, Hold Expirer | Р4 |
| obs | `obs.yml` | Prometheus, Grafana, exporters | Р4 |
| load | `load.yml` | k6 | Р1 |

Поки існує лише `edge.yml` (nginx-заглушка, S0).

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
| postgres_exporter | `PG_EXPORTER_PORT` | 9187 | 19187 | 29187 | 39187 |
| mongodb_exporter | `MONGO_EXPORTER_PORT` | 9216 | 19216 | 29216 | 39216 |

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
```

Адреси конкретних сервісів, які залежать від розкладки (`COORD_ADDR`, `SHARD_<N>_PRIMARY_ADDR`, `MONGO_RS_MEMBERS`, `KAFKA_ADDR`, `REDIS_QUEUE_ADDR`), додає `plan.py` у S7.

## Інвентар (`deploy/inventory.local.yml`, `deploy/inventory.yml`)

```yaml
dcs:
  - name: dc-a
    host: host.containers.internal   # локально; на ноутбуках адреса Tailscale 100.x.y.z
    port_prefix: 1
    roles: [edge]                    # необов'язково: явний список; без нього ролі розкладає plan.py (S7)
```
