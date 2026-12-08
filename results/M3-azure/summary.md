# M3-azure: 15m regions.js на dc-a,dc-b,dc-c,client, інвентар deploy/inventory.yml

- час: 2026-12-08 20:41:26 - 20:56:44, 918 с
- параметри: RATE=5 ітерацій/с на DC, FOREIGN_SHARE=0.2, k6 rc=0
- дашборд: http://100.104.24.26:33000/d/uz-main/uz-booking?from=1796755286249&to=1796756204861
- рестарти за прогін: немає
- unhealthy одразу після k6: немає
- restarting / unhealthy через 2 хв: немає; exited: немає

## Середній RPS за DC (Booking, Search, Admission)

| DC | RPS |
|---|---|
| dc-a | 43.8 |
| dc-b | 44.1 |
| dc-c | 23.6 |

## Invariant Checker

```
Invariant Checker v1, PG 100.104.24.26:35432, усі рейси
  місця: SOLD 17815
  holds: CONFIRMED 11859, CANCELLED 1397
  orders: EXPIRED 2, TICKETED 11859, PAYMENT_FAILED 1395
  payments: FAILED 1395, SUCCEEDED 11859
  tickets: ACTIVE 17815
  [OK  ] місце з двома і більше ACTIVE квитками: 0
  [OK  ] SOLD або ACTIVE квитків більше за місткість рейсу: 0
  [OK  ] SOLD-місце без ACTIVE квитка: 0
  [OK  ] ACTIVE квиток на місце, яке не SOLD: 0
  [OK  ] SUCCEEDED-платіж без квитка і не REFUNDED: 0
  [OK  ] HELD-місце без ACTIVE hold, що його містить: 0
Звірка з логом k6: 17437 квитків у лозі, рейсів 40, вікно 18:41:31..18:56:42 UTC, у tickets за вікном і id 17437
  [OK  ] квиток з логу k6 відсутній у tickets: 0
  [OK  ] квиток з логу k6 не ACTIVE: 0
  [OK  ] ACTIVE квиток прогону відсутній у лозі k6: 0
  [INFO] оплат без відповіді в k6: 0 PAY_UNKNOWN, 0 перервано кінцем тесту; квитків з них у tickets: 0 (невідомий результат для клієнта, не розбіжність)
Порушень: 0
make[1]: Leaving directory '/home/alhaff/Code/uni/distrubuted_systems/final_project'
```

## k6

```
  █ THRESHOLDS 
    checks
    ✓ 'rate>0.99' rate=100.00%
    http_req_duration{name:hold,dc:dc-a,region:foreign}
    http_req_duration{name:hold,dc:dc-a,region:local}
    http_req_duration{name:hold,dc:dc-b,region:foreign}
    http_req_duration{name:hold,dc:dc-b,region:local}
    http_req_duration{name:hold,dc:dc-c,region:foreign}
    http_req_duration{name:hold,dc:dc-c,region:local}
    http_req_duration{name:pay,dc:dc-a,region:foreign}
    http_req_duration{name:pay,dc:dc-a,region:local}
    http_req_duration{name:pay,dc:dc-b,region:foreign}
    http_req_duration{name:pay,dc:dc-b,region:local}
    http_req_duration{name:pay,dc:dc-c,region:foreign}
    http_req_duration{name:pay,dc:dc-c,region:local}
    rate_limited
    ✓ 'count==0' count=0
    server_errors
    ✓ 'count==0' count=0
  █ TOTAL RESULTS 
    checks_total.......: 77554   85.467049/s
    checks_succeeded...: 100.00% 77554 out of 77554
    checks_failed......: 0.00%   0 out of 77554
    ✓ search 200
    ✓ seats 200
    ✓ hold 201 or 409
    ✓ hold seats match
    ✓ pay 200, 402 or 410
    ✓ ticketed
    CUSTOM
    holds_conflict...........................: 138   0.152081/s
    holds_created............................: 12986 14.310997/s
    holds_gave_up............................: 1     0.001102/s
    no_free_seats............................: 503   0.554322/s
    pays_failed..............................: 1371  1.510887/s
    pays_ticketed............................: 11615 12.800111/s
    queue_wait...............................: avg=1.12s    p(50)=1.11s    p(95)=1.16s    p(99)=1.18s    max=1.62s   
    rate_limited.............................: 0     0/s
    server_errors............................: 0     0/s
    tickets_issued...........................: 17437 19.216145/s
    HTTP
    http_req_duration........................: avg=154.8ms  p(50)=59.16ms  p(95)=728.82ms p(99)=919.14ms max=2.4s    
      { expected_response:true }.............: avg=154.8ms  p(50)=59.16ms  p(95)=728.82ms p(99)=919.14ms max=2.4s    
      { name:hold,dc:dc-a,region:foreign }...: avg=79.88ms  p(50)=78.31ms  p(95)=88.9ms   p(99)=108.74ms max=249.4ms 
      { name:hold,dc:dc-a,region:local }.....: avg=59.69ms  p(50)=58.29ms  p(95)=68.55ms  p(99)=79.48ms  max=329.53ms
      { name:hold,dc:dc-b,region:foreign }...: avg=62.52ms  p(50)=58.92ms  p(95)=76.66ms  p(99)=82.12ms  max=318.52ms
      { name:hold,dc:dc-b,region:local }.....: avg=43.67ms  p(50)=41.04ms  p(95)=53.51ms  p(99)=68.21ms  max=177.46ms
      { name:hold,dc:dc-c,region:foreign }...: avg=90.37ms  p(50)=88.46ms  p(95)=99.99ms  p(99)=128.27ms max=238.03ms
      { name:hold,dc:dc-c,region:local }.....: avg=0s       p(50)=0s       p(95)=0s       p(99)=0s       max=0s      
      { name:pay,dc:dc-a,region:foreign }....: avg=671.54ms p(50)=589.46ms p(95)=2.16s    p(99)=2.2s     max=2.22s   
      { name:pay,dc:dc-a,region:local }......: avg=650.12ms p(50)=585.58ms p(95)=2.14s    p(99)=2.17s    max=2.22s   
      { name:pay,dc:dc-b,region:foreign }....: avg=649.7ms  p(50)=598ms    p(95)=928.64ms p(99)=2.17s    max=2.2s    
      { name:pay,dc:dc-b,region:local }......: avg=632.74ms p(50)=568.69ms p(95)=2.13s    p(99)=2.16s    max=2.4s    
      { name:pay,dc:dc-c,region:foreign }....: avg=662.94ms p(50)=609.02ms p(95)=939.65ms p(99)=2.19s    max=2.35s   
      { name:pay,dc:dc-c,region:local }......: avg=0s       p(50)=0s       p(95)=0s       p(99)=0s       max=0s      
    http_req_failed..........................: 0.00% 0 out of 80151
    http_reqs................................: 80151 88.329028/s
    EXECUTION
    dropped_iterations.......................: 12    0.013224/s
    iteration_duration.......................: avg=1.92s    p(50)=1.87s    p(95)=2.32s    p(99)=3.54s    max=3.72s   
```
