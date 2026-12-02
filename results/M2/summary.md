# M2: 15m regions.js на dc-a,dc-b,dc-c

- час: 2026-12-02 18:21:56 - 18:37:03, 906 с
- параметри: RATE=5 ітерацій/с на DC, FOREIGN_SHARE=0.2, k6 rc=0
- дашборд: http://127.0.0.1:33000/d/uz-main/uz-booking?from=1796228516856&to=1796229423112
- рестарти за прогін: немає
- unhealthy одразу після k6: немає
- restarting / unhealthy через 2 хв: немає; exited: немає

## Середній RPS за DC (Booking, Search, Admission)

| DC | RPS |
|---|---|
| dc-a | 45.2 |
| dc-b | 44.4 |
| dc-c | 24.1 |

## Invariant Checker

```
Invariant Checker v1, PG 127.0.0.1:35432, усі рейси
  місця: SOLD 17576
  holds: CONFIRMED 11726, CANCELLED 1266
  orders: TICKETED 11726, PAYMENT_FAILED 1266
  payments: FAILED 1266, SUCCEEDED 11726
  tickets: ACTIVE 17576
  [OK  ] місце з двома і більше ACTIVE квитками: 0
  [OK  ] SOLD або ACTIVE квитків більше за місткість рейсу: 0
  [OK  ] SOLD-місце без ACTIVE квитка: 0
  [OK  ] ACTIVE квиток на місце, яке не SOLD: 0
  [OK  ] SUCCEEDED-платіж без квитка і не REFUNDED: 0
  [OK  ] HELD-місце без ACTIVE hold, що його містить: 0
Звірка з логом k6: 17576 квитків у лозі, рейсів 40, вікно 16:21:56..16:37:02 UTC, у tickets за вікном і id 17576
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
    checks_total.......: 77674   86.009913/s
    checks_succeeded...: 100.00% 77674 out of 77674
    checks_failed......: 0.00%   0 out of 77674
    ✓ search 200
    ✓ seats 200
    ✓ hold 201 or 409
    ✓ hold seats match
    ✓ pay 200, 402 or 410
    ✓ ticketed
    CUSTOM
    holds_conflict...........................: 16    0.017717/s
    holds_created............................: 12992 14.386291/s
    no_free_seats............................: 494   0.547016/s
    pays_failed..............................: 1266  1.401866/s
    pays_ticketed............................: 11726 12.984425/s
    queue_wait...............................: avg=1.02s    p(50)=1s       p(95)=1.04s    p(99)=2.02s    max=2.33s   
    rate_limited.............................: 0     0/s
    server_errors............................: 0     0/s
    tickets_issued...........................: 17576 19.462243/s
    HTTP
    http_req_duration........................: avg=112.76ms p(50)=8.07ms   p(95)=702.59ms p(99)=1.05s    max=2.94s   
      { expected_response:true }.............: avg=112.76ms p(50)=8.07ms   p(95)=702.59ms p(99)=1.05s    max=2.94s   
      { name:hold,dc:dc-a,region:foreign }...: avg=39.55ms  p(50)=20.64ms  p(95)=118.85ms p(99)=356.17ms max=812.39ms
      { name:hold,dc:dc-a,region:local }.....: avg=35.24ms  p(50)=16.44ms  p(95)=124.36ms p(99)=339.61ms max=1.29s   
      { name:hold,dc:dc-b,region:foreign }...: avg=39.18ms  p(50)=21.05ms  p(95)=140.35ms p(99)=338.47ms max=627.57ms
      { name:hold,dc:dc-b,region:local }.....: avg=35.77ms  p(50)=16.67ms  p(95)=120.72ms p(99)=352.18ms max=1.27s   
      { name:hold,dc:dc-c,region:foreign }...: avg=39.66ms  p(50)=20.92ms  p(95)=132.21ms p(99)=349.33ms max=1.31s   
      { name:hold,dc:dc-c,region:local }.....: avg=0s       p(50)=0s       p(95)=0s       p(99)=0s       max=0s      
      { name:pay,dc:dc-a,region:foreign }....: avg=631.25ms p(50)=562.47ms p(95)=1.95s    p(99)=2.15s    max=2.52s   
      { name:pay,dc:dc-a,region:local }......: avg=624.15ms p(50)=554.61ms p(95)=2.08s    p(99)=2.19s    max=2.54s   
      { name:pay,dc:dc-b,region:foreign }....: avg=604.35ms p(50)=542.49ms p(95)=1.1s     p(99)=2.16s    max=2.94s   
      { name:pay,dc:dc-b,region:local }......: avg=625.14ms p(50)=553.68ms p(95)=2.07s    p(99)=2.17s    max=2.67s   
      { name:pay,dc:dc-c,region:foreign }....: avg=620.53ms p(50)=552.75ms p(95)=1.35s    p(99)=2.17s    max=2.61s   
      { name:pay,dc:dc-c,region:local }......: avg=0s       p(50)=0s       p(95)=0s       p(99)=0s       max=0s      
    http_req_failed..........................: 0.00% 0 out of 80192
    http_reqs................................: 80192 88.798142/s
    EXECUTION
    dropped_iterations.......................: 17    0.018824/s
    iteration_duration.......................: avg=1.68s    p(50)=1.61s    p(95)=3.09s    p(99)=3.31s    max=4.58s   
    iterations...............................: 13486 14.933307/s
```
