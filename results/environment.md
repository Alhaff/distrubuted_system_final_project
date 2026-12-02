# Середовище хостів

Блок кожного хоста пише `tools/host_report.py` на цьому хості (S11).

<!-- host:dc-a dc-b dc-c -->
## dc-a dc-b dc-c

Знято 2026-12-02 19:46 EET, інвентар `deploy/inventory.yml`.

| параметр | значення |
|---|---|
| CPU | Intel(R) Core(TM) i5-9300H CPU @ 2.40GHz, 8 потоків |
| RAM | 15.5 ГБ, swap 8.0 ГБ |
| ОС | Fedora Linux 44 (Workstation Edition) |
| ядро | 7.3.6-200.fc44.x86_64 |
| podman | podman version 5.8.9 |
| podman-compose | podman-compose version 1.6.0 |
| мережевий стек podman | netavark pasta |
| tailscale | не встановлено |
| python | 3.14.10 |

| образ | id | створено |
|---|---|---|
| `docker.io/citusdata/citus:14.2.0` | 1fed2639d96b | 2026-09-01 |
| `docker.io/grafana/grafana:12.3.0` | d65277dbf54f | 2025-11-19 |
| `docker.io/grafana/k6:1.4.2` | 82bb722da596 | 2025-11-24 |
| `docker.io/library/mongo:8.0` | e5d4f450ea26 | 2026-11-20 |
| `docker.io/library/nginx:1.27-alpine` | 6769dc3a703c | 2025-04-16 |
| `docker.io/library/redis:7.4-alpine` | bb8953020f65 | 2026-11-09 |
| `docker.io/percona/mongodb_exporter:0.47.1` | d6cd7a74308d | 2025-09-05 |
| `docker.io/prom/prometheus:v3.5.0` | a3bc50fcb50f | 2025-07-14 |
| `docker.io/redpandadata/redpanda:v25.3.18` | 583ff939dd0d | 2026-10-22 |
| `localhost/uz-admission:dev` | 468be77a7adf | 2026-12-02 |
| `localhost/uz-availability-projector:dev` | b1d365420964 | 2026-12-02 |
| `localhost/uz-booking-api:dev` | 684eabc993c4 | 2026-12-02 |
| `localhost/uz-hold-expirer:dev` | 9924eb3a1896 | 2026-12-01 |
| `localhost/uz-outbox-relay:dev` | bcf4f7252f0b | 2026-12-02 |
| `localhost/uz-payment-mock:dev` | f0f7d077dc0b | 2026-12-01 |
| `localhost/uz-router:dev` | 1c8226ae5dd9 | 2026-12-02 |
| `localhost/uz-search-api:dev` | 97cbbf44c464 | 2026-12-01 |
| `quay.io/navidys/prometheus-podman-exporter:v1.17.0` | 2aedba2b99bf | 2025-05-28 |
| `quay.io/prometheuscommunity/postgres-exporter:v0.17.1` | 00c363ef1ad1 | 2025-02-26 |
<!-- /host:dc-a dc-b dc-c -->
