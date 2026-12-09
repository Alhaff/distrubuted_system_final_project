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
| scale-on-global-rep2 | dc1-r15 | 87 | 13.5 | 18.2 | 0.00 | 18 | 0 | 119 / 287 | 70 | 6 | 1.1 | 15230 | dc-a 131/147 dc-b 82/106 dc-c 97/118 | 23 | 0 |
| scale-on-global-rep2 | dc2-r15 | 173 | 27.1 | 36.6 | 0.00 | 47 | 0 | 129 / 260 | 70 | 15 | 1.1 | 15230 | dc-a 163/163 dc-b 158/160 dc-c 95/113 | 40 | 0 |
| scale-on-global-rep2 | dc3-r15 | 259 | 39.9 | 53.7 | 0.00 | 133 | 0 | 177 / 289 | 71 | 26 | 1.2 | 15230 | dc-a 160/177 dc-b 152/177 dc-c 132/146 | 56 | 0 |
| scale-on-global-rep2 | dc1-r30 | 176 | 27.9 | 37.7 | 0.00 | 66 | 0 | 209 / 401 | 79 | 22 | 1.2 | 15230 | dc-a 168/179 dc-b 100/128 dc-c 116/122 | 41 | 0 |
| scale-on-global-rep2 | dc2-r30 | 344 | 52.1 | 69.9 | 0.00 | 531 | 0 | 484 / 748 | 82 | 80 | 1.2 | 15230 | dc-a 179/191 dc-b 175/190 dc-c 112/120 | 76 | 0 |
| scale-on-global-rep2 | dc3-r30 | 418 | 62.2 | 82.2 | 0.00 | 1584 | 0 | 4374 / 4738 | 82 | 1929 | 1.2 | 15230 | dc-a 188/201 dc-b 179/187 dc-c 159/162 | 100 | 0 |
| sat-off-global | dc3-r50 | 324 | 73.1 | 96.7 | 0.00 | 2000 | 0 | 4173 / 4454 | 89 | 8091 | - | 4497 | dc-a 184/187 dc-b 178/183 dc-c 160/161 | 116 | 0 |
| sat-off-global | dc3-r80 | 327 | 73.4 | 96.4 | 0.00 | 2245 | 0 | 3999 / 4261 | 96 | 18752 | - | 4497 | dc-a 185/190 dc-b 174/182 dc-c 130/157 | 138 | 0 |
| sat-off-global-rep2 | dc3-r50 | 318 | 71.7 | 95.4 | 0.00 | 1977 | 0 | 4187 / 4549 | 80 | 8224 | - | 15230 | dc-a 182/184 dc-b 178/190 dc-c 146/162 | 119 | 0 |
| sat-off-global-rep2 | dc3-r80 | 315 | 71.6 | 94.2 | 0.01 | 1846 | 0 | 4302 / 4538 | 80 | 19104 | - | 15230 | dc-a 181/192 dc-b 182/182 dc-c 146/146 | 145 | 0 |
| sat-on-global | dc3-r50 | 416 | 63.7 | 84.1 | 0.00 | 1620 | 0 | 4266 / 4534 | 111 | 9295 | 1.3 | 4497 | dc-a 172/180 dc-b 180/194 dc-c 155/162 | 82 | 0 |
| sat-on-global | dc3-r80 | 423 | 62.2 | 82.4 | 0.00 | 1634 | 0 | 4197 / 4390 | 160 | 20008 | 1.5 | 4497 | dc-a 183/186 dc-b 181/190 dc-c 140/143 | 104 | 0 |
| sat-on-global-rep2 | dc3-r50 | 416 | 61.6 | 81.2 | 0.00 | 1501 | 0 | 4420 / 4680 | 87 | 9170 | 1.2 | 15230 | dc-a 186/207 dc-b 177/179 dc-c 128/147 | 127 | 0 |
| sat-on-global-rep2 | dc3-r80 | 413 | 60.5 | 80.7 | 0.00 | 1716 | 0 | 4463 / 4770 | 100 | 19888 | 1.3 | 15230 | dc-a 182/184 dc-b 188/192 dc-c 140/161 | 140 | 0 |

### Медіани повторів

| частина | точка | прогонів | RPS | hold 201/с | квитків/с | 5xx, % | hold p95 / p99, мс | dropped |
|---|---|---|---|---|---|---|---|---|
| sat-off-global | dc3-r50 | 2 | 321 | 72.4 | 96.0 | 0.00 | 4180 / 4502 | 8158 |
| sat-off-global | dc3-r80 | 2 | 321 | 72.5 | 95.3 | 0.00 | 4151 / 4399 | 18928 |
| sat-on-global | dc3-r50 | 2 | 416 | 62.7 | 82.7 | 0.00 | 4343 / 4607 | 9232 |
| sat-on-global | dc3-r80 | 2 | 418 | 61.3 | 81.5 | 0.00 | 4330 / 4580 | 19948 |
| scale-on-global | dc1-r15 | 2 | 87 | 13.7 | 18.6 | 0.00 | 146 / 353 | 10 |
| scale-on-global | dc2-r15 | 2 | 174 | 27.6 | 37.3 | 0.00 | 139 / 470 | 24 |
| scale-on-global | dc3-r15 | 2 | 261 | 41.0 | 55.3 | 0.00 | 175 / 289 | 26 |
| scale-on-global | dc1-r30 | 2 | 176 | 28.0 | 37.7 | 0.00 | 189 / 330 | 22 |
| scale-on-global | dc2-r30 | 2 | 347 | 53.6 | 71.9 | 0.00 | 455 / 662 | 80 |
| scale-on-global | dc3-r30 | 2 | 416 | 62.4 | 82.8 | 0.01 | 4173 / 4488 | 1994 |

За DC входу:

- scale-on-global/dc1-r15: dc-a 87 RPS, hold p95/p99 174/419 мс, search p95 70 мс
- scale-on-global/dc2-r15: dc-a 88 RPS, hold p95/p99 161/739 мс, search p95 70 мс; dc-b 88 RPS, hold p95/p99 137/589 мс, search p95 50 мс
- scale-on-global/dc3-r15: dc-a 88 RPS, hold p95/p99 158/267 мс, search p95 71 мс; dc-b 88 RPS, hold p95/p99 148/275 мс, search p95 59 мс; dc-c 88 RPS, hold p95/p99 195/330 мс, search p95 61 мс
- scale-on-global/dc1-r30: dc-a 176 RPS, hold p95/p99 169/259 мс, search p95 80 мс
- scale-on-global/dc2-r30: dc-a 175 RPS, hold p95/p99 447/594 мс, search p95 139 мс; dc-b 175 RPS, hold p95/p99 404/567 мс, search p95 130 мс
- scale-on-global/dc3-r30: dc-a 139 RPS, hold p95/p99 3940/4189 мс, search p95 140 мс; dc-b 138 RPS, hold p95/p99 3972/4298 мс, search p95 131 мс; dc-c 138 RPS, hold p95/p99 3991/4268 мс, search p95 127 мс
- scale-on-global-rep2/dc1-r15: dc-a 87 RPS, hold p95/p99 119/287 мс, search p95 70 мс
- scale-on-global-rep2/dc2-r15: dc-a 87 RPS, hold p95/p99 134/264 мс, search p95 70 мс; dc-b 86 RPS, hold p95/p99 127/258 мс, search p95 61 мс
- scale-on-global-rep2/dc3-r15: dc-a 87 RPS, hold p95/p99 157/267 мс, search p95 71 мс; dc-b 85 RPS, hold p95/p99 147/276 мс, search p95 69 мс; dc-c 86 RPS, hold p95/p99 198/315 мс, search p95 72 мс
- scale-on-global-rep2/dc1-r30: dc-a 176 RPS, hold p95/p99 209/401 мс, search p95 79 мс
- scale-on-global-rep2/dc2-r30: dc-a 170 RPS, hold p95/p99 391/633 мс, search p95 83 мс; dc-b 173 RPS, hold p95/p99 539/789 мс, search p95 81 мс
- scale-on-global-rep2/dc3-r30: dc-a 145 RPS, hold p95/p99 4096/4526 мс, search p95 90 мс; dc-b 134 RPS, hold p95/p99 4464/4768 мс, search p95 82 мс; dc-c 139 RPS, hold p95/p99 4416/4769 мс, search p95 75 мс
- sat-off-global/dc3-r50: dc-a 114 RPS, hold p95/p99 4049/4377 мс, search p95 104 мс; dc-b 102 RPS, hold p95/p99 4226/4472 мс, search p95 80 мс; dc-c 107 RPS, hold p95/p99 4207/4473 мс, search p95 77 мс
- sat-off-global/dc3-r80: dc-a 110 RPS, hold p95/p99 3956/4171 мс, search p95 110 мс; dc-b 108 RPS, hold p95/p99 3992/4326 мс, search p95 87 мс; dc-c 108 RPS, hold p95/p99 4030/4295 мс, search p95 79 мс
- sat-off-global-rep2/dc3-r50: dc-a 106 RPS, hold p95/p99 4176/4548 мс, search p95 86 мс; dc-b 106 RPS, hold p95/p99 4148/4512 мс, search p95 80 мс; dc-c 105 RPS, hold p95/p99 4239/4574 мс, search p95 76 мс
- sat-off-global-rep2/dc3-r80: dc-a 107 RPS, hold p95/p99 4268/4526 мс, search p95 89 мс; dc-b 104 RPS, hold p95/p99 4309/4503 мс, search p95 77 мс; dc-c 104 RPS, hold p95/p99 4315/4550 мс, search p95 73 мс
- sat-on-global/dc3-r50: dc-a 146 RPS, hold p95/p99 4129/4399 мс, search p95 116 мс; dc-b 133 RPS, hold p95/p99 4303/4608 мс, search p95 116 мс; dc-c 137 RPS, hold p95/p99 4308/4668 мс, search p95 80 мс
- sat-on-global/dc3-r80: dc-a 143 RPS, hold p95/p99 4180/4401 мс, search p95 164 мс; dc-b 139 RPS, hold p95/p99 4164/4328 мс, search p95 174 мс; dc-c 141 RPS, hold p95/p99 4237/4431 мс, search p95 151 мс
- sat-on-global-rep2/dc3-r50: dc-a 146 RPS, hold p95/p99 4241/4569 мс, search p95 92 мс; dc-b 132 RPS, hold p95/p99 4503/4674 мс, search p95 88 мс; dc-c 137 RPS, hold p95/p99 4467/4738 мс, search p95 75 мс
- sat-on-global-rep2/dc3-r80: dc-a 147 RPS, hold p95/p99 4318/4623 мс, search p95 118 мс; dc-b 131 RPS, hold p95/p99 4557/4860 мс, search p95 97 мс; dc-c 136 RPS, hold p95/p99 4489/4794 мс, search p95 78 мс

## Відкриття продажу (open_sale.js, 3 k6)

| режим | прогін | до 1 % FREE, с | FREE в кінці | запитів | помилки 5xx, % | 409 | hold p95 / p99, мс | queue_wait p95 за DC, с | відмов черги | черга max за DC | CPU VM | CPU k6 max | checker FAIL |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| sale-off-global | run1 | 75.6 | 1 | 26808 | 0.00 | 5136 | 7231 / 7391 | dc-a - dc-b - dc-c - | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 145/151 dc-b 169/170 dc-c 131/142 | 61 | 0 |
| sale-off-global | run2 | 77.4 | 0 | 27455 | 0.00 | 5065 | 6699 / 7146 | dc-a - dc-b - dc-c - | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 137/163 dc-b 174/174 dc-c 86/121 | 104 | 0 |
| sale-off-global-rep3 | run1 | 61.3 | 0 | 32833 | 0.00 | 5461 | 6357 / 6954 | dc-a - dc-b - dc-c - | 0 | dc-a 15230 dc-b 15230 dc-c 15230 | dc-a 172/173 dc-b 179/194 dc-c 110/163 | 120 | 0 |
| sale-on-global | run1 | 85.2 | 5 | 34707 | 0.00 | 4678 | 7700 / 8362 | dc-a 2.1 dc-b 0.1 dc-c 0.1 | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 170/193 dc-b 178/186 dc-c 98/114 | 64 | ? |
| sale-on-global | run2 | 86.2 | 9 | 33268 | 0.00 | 4763 | 7590 / 7937 | dc-a 1.2 dc-b 0.1 dc-c 0.1 | 0 | dc-a 4497 dc-b 4497 dc-c 4497 | dc-a 158/162 dc-b 178/192 dc-c 124/132 | 67 | 0 |
| sale-on-global-rep3 | run1 | 80.9 | 3 | 41553 | 0.00 | 5909 | 7379 / 7651 | dc-a 2.6 dc-b 0.1 dc-c 0.1 | 0 | dc-a 15230 dc-b 15230 dc-c 15230 | dc-a 175/177 dc-b 170/182 dc-c 101/108 | 128 | 0 |
| sale-on-per-dc | run1 | 85.2 | 0 | 36865 | 0.00 | 3886 | 6399 / 6545 | dc-a 13.2 dc-b 5.1 dc-c 1.1 | 0 | dc-a 4497 dc-b 2133 dc-c 1066 | dc-a 164/166 dc-b 178/198 dc-c 108/115 | 121 | 0 |
| sale-on-per-dc | run2 | 83.6 | 0 | 37014 | 0.00 | 3718 | 6718 / 6968 | dc-a 13.2 dc-b 6.1 dc-c 1.2 | 0 | dc-a 4497 dc-b 2175 dc-c 1093 | dc-a 151/181 dc-b 195/195 dc-c 104/106 | 57 | 0 |
| sale-on-per-dc-rep3 | run1 | 74.0 | 0 | 40669 | 0.00 | 3738 | 7256 / 9079 | dc-a 15.2 dc-b 7.2 dc-c 1.2 | 0 | dc-a 15230 dc-b 2477 dc-c 1356 | dc-a 169/193 dc-b 175/180 dc-c 112/133 | 123 | 0 |

### Медіани відкриття продажу

| режим | прогонів | до 1 % FREE, с | 409 | hold p95 / p99, мс | 5xx, % |
|---|---|---|---|---|---|
| sale-off-global | 3 | 75.6 | 5136 | 6699 / 7146 | 0.00 |
| sale-on-global | 3 | 85.2 | 4763 | 7590 / 7937 | 0.00 |
| sale-on-per-dc | 3 | 83.6 | 3738 | 6718 / 6968 | 0.00 |
