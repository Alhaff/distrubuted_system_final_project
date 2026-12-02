# M2: 15m regions.js на dc-a,dc-b,dc-c

- час: 2026-12-02 18:01:22 - 18:18:13, 1010 с
- параметри: RATE=5 ітерацій/с на DC, FOREIGN_SHARE=0.2, k6 rc=2
- дашборд: http://127.0.0.1:33000/d/uz-main/uz-booking?from=1796227282131&to=1796228293035
- рестарти за прогін: немає
- restarting / unhealthy: dc-b_booking-api_1 Up 17 minutes (unhealthy)
dc-b_search-api-2_1 Up 17 minutes (unhealthy)
dc-c_booking-api_1 Up 17 minutes (unhealthy)
dc-c_search-api-1_1 Up 17 minutes (unhealthy)
dc-c_search-api-2_1 Up 17 minutes (unhealthy)
dc-c_redis_1 Up 17 minutes (unhealthy)
dc-c_payment-mock_1 Up 17 minutes (unhealthy)
dc-c_prometheus_1 Up 17 minutes (unhealthy)
dc-c_outbox-relay_1 Up 17 minutes (unhealthy)
dc-c_availability-projector_1 Up 17 minutes (unhealthy); exited: немає

## Середній RPS за DC (Booking, Search, Admission)

| DC | RPS |
|---|---|
| (Prometheus не відповів) | |

## Invariant Checker

```
Invariant Checker v1, PG 127.0.0.1:35432, усі рейси
  місця: HELD 3, SOLD 17293
  holds: CONFIRMED 11503, CANCELLED 1315, ACTIVE 2
  orders: CREATED 2, TICKETED 11503, PAYMENT_FAILED 1315
  payments: FAILED 1315, SUCCEEDED 11503
  tickets: ACTIVE 17293
  [OK  ] місце з двома і більше ACTIVE квитками: 0
  [OK  ] SOLD або ACTIVE квитків більше за місткість рейсу: 0
  [OK  ] SOLD-місце без ACTIVE квитка: 0
  [OK  ] ACTIVE квиток на місце, яке не SOLD: 0
  [OK  ] SUCCEEDED-платіж без квитка і не REFUNDED: 0
  [OK  ] HELD-місце без ACTIVE hold, що його містить: 0
Звірка з логом k6: 17226 квитків у лозі, рейсів 40, вікно 16:01:21..16:18:11 UTC, у tickets за вікном і id 17293
  [OK  ] квиток з логу k6 відсутній у tickets: 0
  [OK  ] квиток з логу k6 не ACTIVE: 0
  [FAIL] ACTIVE квиток прогону відсутній у лозі k6: 6
         {'trip_id': 4004, 'ticket_id': UUID('ef25a43f-b9e8-469f-85a3-a38c262f52f1'), 'order_id': UUID('92b1f8f0-aedc-473c-a81d-91f6fa774dd1'), 'status': 'ACTIVE', 'created_at': datetime.datetime(2026, 12, 2, 16, 16, 44, 616203, tzinfo=zoneinfo.ZoneInfo(key='Etc/UTC'))}
         {'trip_id': 6521, 'ticket_id': UUID('1dbead3d-c237-4ef2-9925-c09e630033e6'), 'order_id': UUID('56288bcf-ee4f-4a2a-b769-4cfd2aa935a4'), 'status': 'ACTIVE', 'created_at': datetime.datetime(2026, 12, 2, 16, 16, 44, 694241, tzinfo=zoneinfo.ZoneInfo(key='Etc/UTC'))}
         {'trip_id': 3418, 'ticket_id': UUID('294cdf28-b9df-49b4-99eb-2c688f55f403'), 'order_id': UUID('9dc399a3-c6c2-4d3a-9959-4b387d25efea'), 'status': 'ACTIVE', 'created_at': datetime.datetime(2026, 12, 2, 16, 16, 46, 13878, tzinfo=zoneinfo.ZoneInfo(key='Etc/UTC'))}
         {'trip_id': 9526, 'ticket_id': UUID('f2bc8eec-89ad-4cd0-b457-adcac9f48271'), 'order_id': UUID('fde4d1a4-3915-486b-b2f8-16dbd5795c09'), 'status': 'ACTIVE', 'created_at': datetime.datetime(2026, 12, 2, 16, 16, 44, 760476, tzinfo=zoneinfo.ZoneInfo(key='Etc/UTC'))}
         {'trip_id': 5110, 'ticket_id': UUID('05015eaf-74ec-4d6d-a29b-4f483bcb8028'), 'order_id': UUID('a222a3cf-7776-4c63-b77a-6fb48363df5f'), 'status': 'ACTIVE', 'created_at': datetime.datetime(2026, 12, 2, 16, 16, 26, 101234, tzinfo=zoneinfo.ZoneInfo(key='Etc/UTC'))}
  [INFO] оплат без відповіді в k6: 0 PAY_UNKNOWN, 43 перервано кінцем тесту; квитків з них у tickets: 61 (невідомий результат для клієнта, не розбіжність)
Порушень: 6
make[1]: *** [Makefile:137: regions] Error 1
make[1]: Leaving directory '/home/alhaff/Code/uni/distrubuted_systems/final_project'
```

## k6

```
    checks[0K
    [32m✓[0m [37m'rate>0.99'[0m [37mrate[0m=[36m99.96%[0m[0K
    http_req_duration{name:hold,dc:dc-a,region:foreign}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m10.44s[0m[0K
    http_req_duration{name:hold,dc:dc-a,region:local}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m6.74s[0m[0K
    http_req_duration{name:hold,dc:dc-b,region:foreign}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m7.52s[0m[0K
    http_req_duration{name:hold,dc:dc-b,region:local}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m11.68s[0m[0K
    http_req_duration{name:hold,dc:dc-c,region:foreign}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m12.84s[0m[0K
    http_req_duration{name:hold,dc:dc-c,region:local}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m0s[0m[0K
    http_req_duration{name:pay,dc:dc-a,region:foreign}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m32.09s[0m[0K
    http_req_duration{name:pay,dc:dc-a,region:local}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m36.73s[0m[0K
    http_req_duration{name:pay,dc:dc-b,region:foreign}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m31.73s[0m[0K
    http_req_duration{name:pay,dc:dc-b,region:local}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m36.25s[0m[0K
    http_req_duration{name:pay,dc:dc-c,region:foreign}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m31.6s[0m[0K
    http_req_duration{name:pay,dc:dc-c,region:local}[0K
    [32m✓[0m [37m'max>=0'[0m [37mmax[0m=[36m0s[0m[0K
    [32m✓[0m [37m'count==0'[0m [37mcount[0m=[36m0[0m[0K
    server_errors[0K
    [31m✗[0m [37m'count==0'[0m [37mcount[0m=[36m26[0m[0K
    checks_total[2;37m.......:[0m [36m76478[0m  [2;36m77.125738/s[0m[0K
```
