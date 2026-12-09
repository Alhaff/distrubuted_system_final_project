# E5: прогноз (записано до прогонів, 2026-12-09)

Середовище: 3 VM Azure, Tailscale. RTT між VM (tailscale ping): dc-a і dc-b 17 мс, dc-a і dc-c 29 мс,
dc-b і dc-c 32 мс. Розклад: шард 1 primary dc-a, standby dc-b; шард 2 primary dc-b, standby dc-a;
coordinator dc-c, standby dc-a. Booking API ходить у worker свого DC (dc-c у coordinator), book_hold і
book_pay виконуються на вузлі шарда. regions.js 5 ітерацій/с на DC, k6 на ноутбуці-клієнті.

## Затримка (sync on/off x FOREIGN_SHARE 0/1, по 3 прогони по 2 хв)

| Величина | Прогноз | Чому |
|---|---|---|
| hold local p50, sync on мінус off | +17..20 мс | один COMMIT чекає підтвердження standby в сусідньому DC (1 RTT dc-a і dc-b) |
| pay local p50, sync on мінус off | +35..60 мс | у pay 2-3 COMMIT (hold у PAYING, результат провайдера, квиток) |
| p99 hold, sync on мінус off | більше за різницю p50 | хвости реплікації і джитер мережі додаються до кожного COMMIT |
| foreign мінус local (будь-який sync) | +20..40 мс на запит | зайвий перехід edge у DC шарда (nginx через router) |
| частка 5xx | 0 в усіх режимах | |
| застарілі читання (projector lag p95) | однакові для on і off, сотні мс | проекція Mongo оновлюється з Kafka, а не з репліки PG; sync PG на неї не впливає |

## Втрати (SIGKILL primary шарда 1 під навантаженням, failover.sh, по 10 повторів)

| Величина | sync on | sync off | Чому |
|---|---|---|---|
| втрачені квитки | 0 | 0, щонайбільше 1-2 за 10 повторів | async lag кілька мс, квитків близько 6 за секунду: вікно втрати мале |
| простій записів шарда після kill | 30-45 с | 6-15 с як в E6 | при sync on новий primary має synchronous_standby_names = '*' і не має standby до кінця rejoin: кожен COMMIT чекає |
| порушення checker | 0 | 0 | |
