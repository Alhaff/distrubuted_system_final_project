# E1: зведення прогонів

CPU: сума контейнерів VM, % одного ядра (2 vCPU = 200 %), p95/max за прогін. 409 не відмова.

## Регіони (regions.js)

| частина | точка | RPS | hold 201/с | квитків/с | помилки 5xx, % | 409 | 429 | hold p95 / p99, мс | search p95, мс | dropped | queue_wait p95, с | черга max | CPU VM | CPU k6 max | checker FAIL |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| scale-on-global | dc1-r15 | 87 | 14.0 | 19.1 | 0.00 | 14 | 0 | 174 / 419 | 70 | 13 | 1.1 | 4497 | dc-a 153/165 dc-b 110/116 dc-c 102/105 | 21 | 0 |
| scale-on-global | dc2-r15 | 175 | 28.0 | 38.1 | 0.00 | 54 | 0 | 149 / 679 | 69 | 34 | 1.1 | 4497 | dc-a 145/155 dc-b 140/162 dc-c 117/124 | 38 | 0 |
| scale-on-global | dc3-r15 | 264 | 42.0 | 57.0 | 0.00 | 136 | 0 | 173 / 289 | 69 | 27 | 1.2 | 4497 | dc-a 166/167 dc-b 165/166 dc-c 131/139 | 57 | 0 |
| scale-on-global | dc1-r30 | 176 | 28.0 | 37.7 | 0.00 | 58 | 0 | 169 / 259 | 80 | 21 | 1.2 | 4497 | dc-a 166/182 dc-b 127/148 dc-c 100/102 | 39 | 0 |
| scale-on-global | dc2-r30 | 350 | 55.0 | 73.8 | 0.00 | 606 | 0 | 426 / 575 | 134 | 81 | 1.2 | 4497 | dc-a 184/187 dc-b 173/185 dc-c 111/126 | 71 | 0 |
| scale-on-global | dc3-r30 | 415 | 62.7 | 83.5 | 0.01 | 1496 | 0 | 3973 / 4238 | 134 | 2060 | 1.3 | 4497 | dc-a 180/186 dc-b 172/185 dc-c 150/169 | 101 | 0 |
| sat-off-global | dc3-r50 | 324 | 73.1 | 96.7 | 0.00 | 2000 | 0 | 4173 / 4454 | 89 | 8091 | - | 4497 | dc-a 184/187 dc-b 178/183 dc-c 160/161 | 116 | 0 |
| sat-off-global | dc3-r80 | 327 | 73.4 | 96.4 | 0.00 | 2245 | 0 | 3999 / 4261 | 96 | 18752 | - | 4497 | dc-a 185/190 dc-b 174/182 dc-c 130/157 | 138 | 0 |
| sat-on-global | dc3-r50 | 416 | 63.7 | 84.1 | 0.00 | 1620 | 0 | 4266 / 4534 | 111 | 9295 | 1.3 | 4497 | dc-a 172/180 dc-b 180/194 dc-c 155/162 | 82 | 0 |
| sat-on-global | dc3-r80 | 423 | 62.2 | 82.4 | 0.00 | 1634 | 0 | 4197 / 4390 | 160 | 20008 | 1.5 | 4497 | dc-a 183/186 dc-b 181/190 dc-c 140/143 | 104 | 0 |

За DC входу:

- scale-on-global/dc1-r15: dc-a 87 RPS, hold p95/p99 174/419 мс, search p95 70 мс
- scale-on-global/dc2-r15: dc-a 88 RPS, hold p95/p99 161/739 мс, search p95 70 мс; dc-b 88 RPS, hold p95/p99 137/589 мс, search p95 50 мс
- scale-on-global/dc3-r15: dc-a 88 RPS, hold p95/p99 158/267 мс, search p95 71 мс; dc-b 88 RPS, hold p95/p99 148/275 мс, search p95 59 мс; dc-c 88 RPS, hold p95/p99 195/330 мс, search p95 61 мс
- scale-on-global/dc1-r30: dc-a 176 RPS, hold p95/p99 169/259 мс, search p95 80 мс
- scale-on-global/dc2-r30: dc-a 175 RPS, hold p95/p99 447/594 мс, search p95 139 мс; dc-b 175 RPS, hold p95/p99 404/567 мс, search p95 130 мс
- scale-on-global/dc3-r30: dc-a 139 RPS, hold p95/p99 3940/4189 мс, search p95 140 мс; dc-b 138 RPS, hold p95/p99 3972/4298 мс, search p95 131 мс; dc-c 138 RPS, hold p95/p99 3991/4268 мс, search p95 127 мс
- sat-off-global/dc3-r50: dc-a 114 RPS, hold p95/p99 4049/4377 мс, search p95 104 мс; dc-b 102 RPS, hold p95/p99 4226/4472 мс, search p95 80 мс; dc-c 107 RPS, hold p95/p99 4207/4473 мс, search p95 77 мс
- sat-off-global/dc3-r80: dc-a 110 RPS, hold p95/p99 3956/4171 мс, search p95 110 мс; dc-b 108 RPS, hold p95/p99 3992/4326 мс, search p95 87 мс; dc-c 108 RPS, hold p95/p99 4030/4295 мс, search p95 79 мс
- sat-on-global/dc3-r50: dc-a 146 RPS, hold p95/p99 4129/4399 мс, search p95 116 мс; dc-b 133 RPS, hold p95/p99 4303/4608 мс, search p95 116 мс; dc-c 137 RPS, hold p95/p99 4308/4668 мс, search p95 80 мс
- sat-on-global/dc3-r80: dc-a 143 RPS, hold p95/p99 4180/4401 мс, search p95 164 мс; dc-b 139 RPS, hold p95/p99 4164/4328 мс, search p95 174 мс; dc-c 141 RPS, hold p95/p99 4237/4431 мс, search p95 151 мс

## Відкриття продажу (open_sale.js, 3 k6)

| режим | прогін | до 1 % FREE, с | FREE в кінці | запитів | помилки 5xx, % | 409 | hold p95 / p99, мс | queue_wait p95 за DC, с | відмов черги | черга max за DC | CPU VM | CPU k6 max | checker FAIL |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| sale-off-global | run1 | 75.6 | 1 | 26808 | 0.00 | 5136 | 7231 / 7391 | dc-a - dc-b - dc-c - | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 145/151 dc-b 169/170 dc-c 131/142 | 61 | 0 |
| sale-off-global | run2 | 77.4 | 0 | 27455 | 0.00 | 5065 | 6699 / 7146 | dc-a - dc-b - dc-c - | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 137/163 dc-b 174/174 dc-c 86/121 | 104 | 0 |
| sale-on-global | run1 | 85.2 | 5 | 34707 | 0.00 | 4678 | 7700 / 8362 | dc-a 2.1 dc-b 0.1 dc-c 0.1 | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 170/193 dc-b 178/186 dc-c 98/114 | 64 | ? |
| sale-on-global | run2 | 86.2 | 9 | 33268 | 0.00 | 4763 | 7590 / 7937 | dc-a 1.2 dc-b 0.1 dc-c 0.1 | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 158/162 dc-b 178/192 dc-c 124/132 | 67 | 0 |
| sale-on-per-dc | run1 | 85.2 | 0 | 36865 | 0.00 | 3886 | 6399 / 6545 | dc-a 13.2 dc-b 5.1 dc-c 1.1 | 0 | dc-a 4497 dc-b 2133 dc-c 1066 | dc-a 164/166 dc-b 178/198 dc-c 108/115 | 121 | 0 |
| sale-on-per-dc | run2 | 83.6 | 0 | 37014 | 0.00 | 3718 | 6718 / 6968 | dc-a 13.2 dc-b 6.1 dc-c 1.2 | 0 | dc-a 4497 dc-b 2175 dc-c 1093 | dc-a 151/181 dc-b 195/195 dc-c 104/106 | 57 | 0 |
