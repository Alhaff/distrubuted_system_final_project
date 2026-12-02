# M3: 15m regions.js на dc-a,dc-b,dc-c, інвентар deploy/inventory.yml

- час: 2026-12-02 19:50:20 - 20:05:25, 905 с
- параметри: RATE=5 ітерацій/с на DC, FOREIGN_SHARE=0.2, k6 rc=0
- дашборд: http://192.168.50.17:33000/d/uz-main/uz-booking?from=1796233820204&to=1796234725691
- рестарти за прогін: немає
- unhealthy одразу після k6: немає
- restarting / unhealthy через 2 хв: немає; exited: немає

## Середній RPS за DC (Booking, Search, Admission)

| DC | RPS |
|---|---|
| dc-a | 44.8 |
| dc-b | 44.2 |
| dc-c | 24.2 |

## Invariant Checker

```
Invariant Checker v1, PG 192.168.50.17:35432, усі рейси
  місця: SOLD 18504
  holds: CONFIRMED 12351, CANCELLED 1357
  orders: TICKETED 12351, PAYMENT_FAILED 1357
  payments: FAILED 1357, SUCCEEDED 12351
  tickets: ACTIVE 18504
  [OK  ] місце з двома і більше ACTIVE квитками: 0
  [OK  ] SOLD або ACTIVE квитків більше за місткість рейсу: 0
  [OK  ] SOLD-місце без ACTIVE квитка: 0
  [OK  ] ACTIVE квиток на місце, яке не SOLD: 0
  [OK  ] SUCCEEDED-платіж без квитка і не REFUNDED: 0
  [OK  ] HELD-місце без ACTIVE hold, що його містить: 0
Звірка з логом k6: 17545 квитків у лозі, рейсів 40, вікно 17:50:20..18:05:25 UTC, у tickets за вікном і id 17545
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
    checks_total.......: 77646   86.041588/s
    checks_succeeded...: 100.00% 77646 out of 77646
    checks_failed......: 0.00%   0 out of 77646
    ✓ search 200
    ✓ seats 200
    ✓ hold 201 or 409
    ✓ hold seats match
    ✓ pay 200, 402 or 410
    ✓ ticketed
    CUSTOM
    holds_conflict...........................: 6     0.006649/s
    holds_created............................: 12986 14.39013/s
    no_free_seats............................: 506   0.560712/s
    pays_failed..............................: 1282  1.420618/s
    pays_ticketed............................: 11704 12.969512/s
    queue_wait...............................: avg=1.01s    p(50)=1s       p(95)=1.03s    p(99)=1.06s    max=2.05s   
    rate_limited.............................: 0     0/s
    server_errors............................: 0     0/s
    tickets_issued...........................: 17545 19.442079/s
    HTTP
    http_req_duration........................: avg=105.71ms p(50)=5.09ms   p(95)=675.61ms p(99)=958.17ms max=2.88s   
      { expected_response:true }.............: avg=105.71ms p(50)=5.09ms   p(95)=675.61ms p(99)=958.17ms max=2.88s   
      { name:hold,dc:dc-a,region:foreign }...: avg=30.69ms  p(50)=14.77ms  p(95)=111ms    p(99)=253.88ms max=484.32ms
      { name:hold,dc:dc-a,region:local }.....: avg=26ms     p(50)=11.13ms  p(95)=93.08ms  p(99)=261.47ms max=828.65ms
      { name:hold,dc:dc-b,region:foreign }...: avg=27.64ms  p(50)=13.71ms  p(95)=94.4ms   p(99)=219.68ms max=461.85ms
      { name:hold,dc:dc-b,region:local }.....: avg=26.4ms   p(50)=10.9ms   p(95)=89.92ms  p(99)=259.17ms max=794.41ms
      { name:hold,dc:dc-c,region:foreign }...: avg=29.67ms  p(50)=14.23ms  p(95)=106.74ms p(99)=261.72ms max=826.08ms
      { name:hold,dc:dc-c,region:local }.....: avg=0s       p(50)=0s       p(95)=0s       p(99)=0s       max=0s      
      { name:pay,dc:dc-a,region:foreign }....: avg=597.41ms p(50)=545.21ms p(95)=1.15s    p(99)=2.11s    max=2.28s   
      { name:pay,dc:dc-a,region:local }......: avg=593.99ms p(50)=527.57ms p(95)=2.06s    p(99)=2.13s    max=2.88s   
      { name:pay,dc:dc-b,region:foreign }....: avg=619.87ms p(50)=552.09ms p(95)=2.07s    p(99)=2.12s    max=2.67s   
      { name:pay,dc:dc-b,region:local }......: avg=596.27ms p(50)=530.71ms p(95)=2.06s    p(99)=2.13s    max=2.62s   
      { name:pay,dc:dc-c,region:foreign }....: avg=600.81ms p(50)=535.65ms p(95)=2.06s    p(99)=2.15s    max=2.49s   
      { name:pay,dc:dc-c,region:local }......: avg=0s       p(50)=0s       p(95)=0s       p(99)=0s       max=0s      
    http_req_failed..........................: 0.00% 0 out of 80029
    http_reqs................................: 80029 88.682253/s
    EXECUTION
    dropped_iterations.......................: 10    0.011081/s
    iteration_duration.......................: avg=1.63s    p(50)=1.57s    p(95)=3.08s    p(99)=3.22s    max=3.9s    
    iterations...............................: 13492 14.950842/s
```
