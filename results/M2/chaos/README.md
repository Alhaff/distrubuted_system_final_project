# M2: dc-down dc-b під коротким прогоном

`make regions RATE=3 DURATION=4m FOREIGN_SHARE=0.2` (після 15-хвилинного прогону, без reset), на 60-й секунді
`tools/chaos.sh dc-down dc-b`, ще через 90 с `tools/chaos.sh dc-up dc-b`.

- results/chaos.log: dc-down dc-b 16:39:24.486 UTC (stop 18.3 с), dc-up dc-b 16:41:12.783 UTC (start 5.0 с)
- дашборд (з анотаціями chaos): див. link.txt
- RPS dc-b (Prometheus, крок 15 с): 24-28 до відмови, розрив ряду поки DC зупинено, 20-29 після dc-up;
  "Доступні targets": down dc-b = 5 (booking, admission, search, router, mongodb)
- k6: server_errors 507, http_req_failed 7.8 %, checks 98.03 %
- Invariant Checker: 0 порушень, звірка з логом k6 2223 з 2223
