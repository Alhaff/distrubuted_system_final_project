# Як бронюються квитки при розгортанні в кількох дата-центрах

Головне правило: **читає кожен у себе, а записує кожен «вдома в рейсу»**.
Пошук і перегляд обслуговує найближчий DC, а hold і продаж виконує лише primary шарда, якому належить рейс.

## Схема

```
              DNS (кілька A-записів / GeoDNS)
           ┌────────────┼────────────┐
         DC-A          DC-B         DC-C
     nginx+Search   nginx+Search  nginx+Search      <- читання локально
     Booking API    Booking API   Booking API
     Mongo (P)      Mongo (S)     Mongo (S)
     шард 1 PRIMARY шард 2 PRIMARY coordinator
     шард 2 standby шард 1 standby                   <- запис іде в DC шарда
     coord standby                                   (реплікація sync)
```

Primary шардів рознесені по різних DC, тож падіння одного DC зупиняє продаж лише для рейсів його шардів.
Coordinator стоїть у DC без primary шардів: якщо впаде DC з шардом, coordinator живий і може виконати failover (`citus_update_node`).
Booking API шле SQL на worker свого DC (Citus 11+, «query from any node»), тож coordinator не стоїть на шляху кожного запиту. Це ще треба перевірити на стенді.

## Приклад

- 3 дата-центри: DC-A, DC-B, DC-C.
- Рейс 743К Київ - Львів. За `trip_id` він потрапив у **шард 2**, primary шарда 2 стоїть у **DC-B**, його синхронний standby у DC-A.
- Пасажир Оля зі Львова, найближчий до неї DC-A.
- RTT між DC ≈ 20 мс (орієнтовно).

## Крок за кроком

**1. Вхід.** DNS повертає Олі адресу найближчого вузла, тобто nginx у DC-A. Усе подальше вона відправляє туди.

**2. Черга.** Оля стає в чергу. Admission у DC-A видає токен, підписаний HMAC. Будь-який DC може перевірити цей токен без звернення до інших.

**3. Пошук і схема вагона, усе локально в DC-A.** Search API читає secondary MongoDB у DC-A. Відповідь за кілька мілісекунд, міжрегіональних запитів немає. Наявність може трохи відставати, і це нормально.

**4. Hold, тут запит іде в «домашній» DC рейсу.**

```
Оля ─► nginx (DC-A)
         │  дивиться trip_id = 743К ─► таблиця маршрутизації: шард 2 ─► DC-B
         ▼
       Booking API (DC-B) ─► шард 2 PRIMARY (DC-B)
                                │ UPDATE seat_inventory ... WHERE місце вільне
                                │ COMMIT ─► чекає підтвердження від standby в DC-A (sync)
                                ▼
       201 hold ◄────────────────┘
```

Важливо: **немає жодного вузла, крім primary шарда 2, де можна захопити місце в 743К.** Хоч би з якого DC прийшов запит, він потрапить саме туди. Звідси гарантія відсутності подвійного продажу.

Таблиця маршрутизації (`trip_id` -> шард -> DC) невелика. Вона береться з метаданих Citus (`pg_dist_shard`, `pg_dist_placement`), тримається в пам'яті nginx/Booking API і оновлюється при failover.

Затримка для Олі: 1 RTT DC-A -> DC-B плюс 1 RTT синхронної реплікації назад у DC-A, тобто ≈ 40 мс мережі.
Користувач у DC-B, який купує той самий рейс, мав би ≈ 20 мс (лише реплікація).

**5. Оплата і квиток.** Так само в DC-B: Booking API викликає платіжний сервіс, потім `UPDATE ... SET status='SOLD' WHERE hold_id = ...`, створює квиток і подію в outbox. Усе це одна транзакція на primary шарда 2.

**6. Оновлення наявності скрізь.** Outbox Relay у DC-B відправляє подію `SeatSold` у Redpanda. Projector пише в primary MongoDB, і реплікація Mongo доносить зміну до secondary в DC-A і DC-C. Користувачі в усіх DC побачать на одне вільне місце менше. Затримка від десятків до сотень мілісекунд.

## Що, якщо двоє одночасно хочуть одне місце

Оля в DC-A і Тарас у DC-C одночасно тиснуть «місце 14».
Обидва запити йдуть в одне місце: primary шарда 2 у DC-B. Там вони впираються в row lock одного рядка.
Перший отримує hold, другий `409 SEAT_TAKEN`.
Різні точки входу нічого не змінюють, бо рішення приймає одна машина.

## Що, якщо DC-B згорів

1. Запити на рейси шарда 2 отримують `503`. Рейси шарда 1 (primary в DC-A) продаються далі, ніби нічого не сталося.
2. Failover: standby шарда 2 у DC-A стає primary (`promote` + `citus_update_node`), таблиця маршрутизації тепер вказує шард 2 -> DC-A.
3. Оскільки реплікація була синхронною, усі підтверджені продажі вже є в DC-A, і жоден квиток не втрачено.
4. Продаж 743К продовжується з DC-A. Олі тепер навіть швидше, бо рейс став для неї локальним.

## Чому не можна приймати hold у кожному DC незалежно

Місце 14 у вагоні 5 існує в одному екземплярі.
Якщо приймати hold на нього у двох DC незалежно (multi-leader), отримаємо конфлікт, який не можна вирішити «last write wins», бо це і є подвійний продаж.
Тому кожен рейс має одного leader-а (primary свого шарда). Так само роблять Spanner і CockroachDB: leader для діапазону ключів розміщується ближче до тих, хто його пише.

## Черга допуску в кількох DC

Токен підписаний HMAC, тож перевіряється в будь-якому DC без спільного стану. Видача токенів має два варіанти:

| Варіант | Плюси | Мінуси |
|---|---|---|
| Одна спільна черга в Redis | Справедливо для всіх | Залежність від одного вузла, міжрегіональні запити на опитування |
| Своя черга в кожному DC з часткою `ADMIT_RATE` (наприклад, 3 × 70 користувачів/с) | Кожен DC працює незалежно | Черги в різних DC рухаються з різною швидкістю |

## Підсумок

| Операція | Де виконується | Узгодженість | Мережа |
|---|---|---|---|
| Черга, перевірка токена | найближчий DC | локально | 0 міжрегіональних RTT |
| Пошук, схема вагона | найближчий DC | eventual | 0 |
| Hold, оплата, квиток | DC, де primary шарда рейсу | сильна | 1 RTT до цього DC + 1 RTT sync-реплікації |
| Оновлення наявності | primary Mongo, далі репліки | eventual | асинхронно |

Запитів на запис 2-3 із ~10 за сесію користувача, тож більшість роботи лишається локальною, а коректність забезпечує одна машина на рейс.

---

# Демонстрація з ноутбуків у різних місцях

Ноутбуки трьох учасників грають роль дата-центрів, четвертий дає навантаження і показує дашборд.
Зібратись в одній кімнаті не вийде, статичних IP теж немає. Обидві проблеми вирішує mesh-VPN.

## Мережа: Tailscale замість статичних IP

Статичний чи публічний IP не потрібен. Tailscale (або ZeroTier) сам проходить крізь домашні NAT, і кожен ноутбук отримує постійну адресу `100.x.y.z` та ім'я (`dc-a`, `dc-b`, ...), які не змінюються, хоч би де ноутбук був.
Безкоштовний план Tailscale Personal: до 6 користувачів, пристроїв без ліміту, лише некомерційне використання ([pricing](https://tailscale.com/pricing?plan=personal)). ZeroTier безкоштовно дає 10 пристроїв і 1 мережу ([pricing](https://www.zerotier.com/pricing)). Ліміти перевірено 2026-12-01.

Один учасник створює мережу (tailnet) і запрошує решту.

### Встановлення Tailscale

Fedora (dnf5, Fedora 41 і новіші):

```bash
sudo dnf config-manager addrepo --from-repofile=https://pkgs.tailscale.com/stable/fedora/tailscale.repo
sudo dnf install -y tailscale
sudo systemctl enable --now tailscaled
```

Ubuntu (репозиторій під свою версію, кодове ім'я береться з `/etc/os-release`):

```bash
. /etc/os-release
curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/$VERSION_CODENAME.noarmor.gpg | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/$VERSION_CODENAME.tailscale-keyring.list | sudo tee /etc/apt/sources.list.d/tailscale.list
sudo apt-get update && sudo apt-get install -y tailscale
sudo systemctl enable --now tailscaled
```

На обох системах можна замість цього скористатись офіційним скриптом: `curl -fsSL https://tailscale.com/install.sh | sh`.

Далі однаково:

```bash
sudo tailscale up --hostname=dc-a   # dc-b, dc-c: ім'я свого DC; відкриє посилання для входу в tailnet
tailscale ip -4                     # адреса 100.x.y.z для host у deploy/inventory.yml
tailscale status                    # видно інші ноутбуки
```

Firewall: на Fedora пункт 1 чекліста нижче. На Ubuntu, якщо увімкнено ufw (`sudo ufw status`): `sudo ufw allow in on tailscale0`.

Клієнт на Linux консольний. Пристроями керують в адмін-консолі https://login.tailscale.com/admin. Локальний вебінтерфейс дає `tailscale web`, неофіційний GUI: Trayscale з Flathub.

Що змінюється порівняно з однією кімнатою:

- **Затримка між DC справжня**, ≈ 10-40 мс залежно від провайдерів. Netem не потрібен: міряємо RTT (`tailscale ping dc-b`) і записуємо у звіт.
- **З'єднання має бути прямим.** `tailscale ping` повинен показувати `via <ip:port>`. Якщо там `via DERP(...)`, трафік іде через relay і затримка більша та нестабільна. Таке часто буває з мобільним інтернетом (CGNAT). Діагностика: `tailscale netcheck`.
- **Домашній upload обмежує навантаження.** Від k6 до gateway при ≈ 5 500 RPS × ~1 КБ ≈ 44 Мбіт/с. Тому навантаження ділимо: **кожен DC-ноутбук запускає свій k6 на себе** («місцеві користувачі»), а четвертий ноутбук дає невеликий потік «користувачів з іншого регіону» і показує дашборд. Це ще й реалістичніше: більшість користувачів іде в найближчий DC.

GeoDNS емулюємо на боці k6: кожен сценарій-регіон має свій `BASE`:

```js
export const options = { scenarios: {
  lviv:    { executor: 'constant-arrival-rate', rate: 300, timeUnit: '1s', duration: '5m', preAllocatedVUs: 500, env: { BASE: 'http://dc-a:8080' } },
  kyiv:    { executor: 'constant-arrival-rate', rate: 300, timeUnit: '1s', duration: '5m', preAllocatedVUs: 500, env: { BASE: 'http://dc-b:8080' } },
  kharkiv: { executor: 'constant-arrival-rate', rate: 300, timeUnit: '1s', duration: '5m', preAllocatedVUs: 500, env: { BASE: 'http://dc-c:8080' } },
}};
```

20 тис. «живих» VU з одного ноутбука k6 не потягне: кожен VU має свій JS-рантайм і помітно пам'яті. Тому навантаження будуємо на швидкості надходження (`constant-arrival-rate` / `ramping-arrival-rate`), а не на кількості VU. Наприклад, опитування черги 20 тис. користувачами = 4 000 запитів/с до Admission.

Якщо колись усе ж вдасться зібратись в одній мережі, затримку між DC можна задати штучно через `tc netem` лише для трафіку до інших DC:

```bash
IF=tailscale0
sudo tc qdisc add dev $IF root handle 1: prio
sudo tc qdisc add dev $IF parent 1:3 handle 30: netem delay 10ms 2ms
sudo tc filter add dev $IF parent 1: protocol ip u32 match ip dst <IP_інший_DC>/32 flowid 1:3
# прибрати: sudo tc qdisc del dev $IF root
```

## Чекліст налаштування кожного хоста

1. **Firewall у Fedora:** `sudo firewall-cmd --zone=trusted --add-interface=tailscale0 --permanent && sudo firewall-cmd --reload`.
2. **Порти:** rootless Podman не публікує порти < 1024, тому 8080, 5432, 27017, 9092.
3. **Адреси всередині контейнерів:** MagicDNS-імена з контейнерів можуть не резолвитись, тож IP інших хостів передаємо через `.env` + `extra_hosts`.
4. **Сервіси, які повідомляють клієнтам власну адресу**, налаштовуємо на адреси `100.x`:
   - Mongo: `rs.initiate` / `rs.add`;
   - Redpanda: `advertised_kafka_addr`;
   - Citus: `citus_add_node`.

   Це найчастіша причина, чому з одного ноутбука все працює, а з іншого ні.
5. **Годинники:** `chronyc tracking`, розбіжність у мілісекундах. Від неї залежить, чи прострочений hold.
6. **Живлення:** ноутбук на зарядці, сон вимкнений.
7. **Ефемерні порти:** порти DC з префіксом 3 і більше (dc-c 3xxxx) лежать у діапазоні 32768-60999, і вихідне з'єднання (наприклад, pasta до Redis) може зайняти порт до старту контейнера: так одного разу не стартувала Grafana на 33000. На хості такого DC порти резервуємо, точний список для свого інвентаря друкує `make check-host`. Для dc-c:

   ```bash
   # одразу (до перезавантаження)
   sudo sysctl -w net.ipv4.ip_local_reserved_ports=33000,35432,36379,37017,38010,38020,38030,38040,38050,38060,38070,38080,38090,39090,39092,39187,39216,39644
   # назавжди
   echo 'net.ipv4.ip_local_reserved_ports = 33000,35432,36379,37017,38010,38020,38030,38040,38050,38060,38070,38080,38090,39090,39092,39187,39216,39644' | sudo tee /etc/sysctl.d/90-uz.conf
   ```

   Якщо роль додає новий порт, список треба оновити (знову `make check-host`).
8. **Перевірка:** `make check-host INVENTORY=deploy/inventory.yml` перевіряє пункти 1, 5, 6, 7, порти, podman і `tailscale ping`; має бути "усе OK".

## Гнучка кількість пристроїв

Розгортання описується **ролями, а не машинами**. Файл `deploy/inventory.yml` містить список доступних хостів, а `deploy/plan.py` за правилами нижче розкладає ролі і генерує для кожного DC `.env` та список role-файлів. Кожна роль - окремий compose-файл у `deploy/roles/`, кожен DC - окремий compose-проєкт із цих ролей. Локально (`inventory.local.yml`, `make up-local`) усі DC-проєкти працюють на одному ноутбуці й спілкуються лише через адресу хоста та порти, тож перехід на кілька ноутбуків змінює лише інвентар.

```yaml
# deploy/inventory.yml
hosts:
  - { name: dc-a, ip: 100.101.1.10, db: true }
  - { name: dc-b, ip: 100.101.1.11, db: true }
  - { name: dc-c, ip: 100.101.1.12, db: true }
  - { name: client, ip: 100.101.1.13, db: false }   # k6, mongo arbiter за потреби
```

**Ролі** (кожна є окремим compose-файлом у `deploy/roles/`):

| Роль | Що це | Скільки потрібно |
|---|---|---|
| `edge` | nginx + Admission + Search + Booking | на кожному DC-хості (кожен є точкою входу) |
| `coord` / `coord-standby` | Citus coordinator і його репліка | 1 + 1 |
| `shard-N-primary` / `shard-N-standby` | worker-и Citus | 1 + 1 на шард |
| `mongo` / `mongo-arbiter` | член replica set | 3 голоси разом |
| `redpanda`, `obs` | події, Prometheus/Grafana | по 1 |
| `load` | k6 | 1+ |

**Правила розкладки:**

1. Primary і його standby ніколи не на одному хості.
2. MongoDB: непарна кількість голосів на різних хостах. Інакше після відмови однієї машини решта не набере більшості, і запис у Mongo зупиниться.
3. Coordinator на хості без primary шардів (якщо DC лише два, на будь-якому з них). Primary шардів розносяться рівномірно по решті хостів з `db: true`, standby навхрест.
4. k6 по можливості не на хості з БД.

**Розкладка залежно від кількості пристроїв:**

| Пристроїв | Розкладка | Що можна показати |
|---|---|---|
| **4** | 3 DC + клієнт. Шарди: primary на DC-A і DC-B, standby навхрест. Coordinator на DC-C, його standby на DC-A. Mongo на всіх трьох DC | Усе: локальне читання, запис у «домашній» DC, відмова DC |
| **3** | 3 DC, k6 частинами на кожному | Те саме, але навантаження «їсть» ресурси DC, це зазначаємо у звіті |
| **2** | 2 DC, шарди навхрест. Mongo: 2 члени + `arbiter` (голос без даних) на третьому пристрої: клієнтський ноутбук, телефон, хмарна VM. Без третього голосу відмова будь-якого DC зупиняє запис у Mongo | Шардинг і реплікація. Наочно, навіщо кворуму третій вузол |
| **1** | Усі DC-проєкти на одному ноутбуці (`make up-local`) | Розробка і функціональне демо. Відмову DC імітує зупинка DC-проєкту, затримки між DC немає |

**Зміна кількості вузлів на ходу** (без перезапуску системи):

- **Хтось приєднався пізніше:**
  - Citus: `citus_add_node(...)` + `citus_rebalance_start()`, шарди переїжджають на новий вузол;
  - Mongo: `rs.add("dc-d:27017")`;
  - nginx: новий `edge` додається в upstream.
- **Хтось планово виходить:**
  - Citus: `citus_drain_node(...)` переносить шарди, потім `citus_remove_node(...)`;
  - Mongo: `rs.remove(...)`.
- **Хтось раптово зник:** це сценарій failover (promote standby + `citus_update_node`), Mongo перевибирає primary сам.

Пункт «масштабування без зупинки системи» з нефункціональних вимог тут виконується буквально. Підключити ще один ноутбук наживо під навантаженням і показати, як Citus переносить на нього шарди, - сильний момент для демо.

## Як зіграти відмову DC

| Дія | Що імітує |
|---|---|
| `sudo tailscale down` або `nmcli networking off` | Мережевий розділ: DC зник з мережі, але процеси живі. Найцікавіше для Mongo і Citus |
| `podman stop` усіх контейнерів хоста | Падіння сервісів |
| Закрити кришку ноутбука | Найефектніше на демо (сон має бути дозволений лише на цей момент) |

## DC на віртуалках Azure, ноутбук як легкий клієнт

**Не перевірено** на справжньому запуску. Ціни й назви розмірів з порталу Azure for Students станом на 2026-12-08.

Схема: три VM (dc-a, dc-b, dc-c) несуть усі ролі з БД, ноутбук лише клієнт (`db: false`). На клієнті нічого не піднімається (`make up` не потрібен): з нього запускаються `make bootstrap-multi`, `make seed`, k6 і відкриваються Grafana та gateway у браузері. Усі хости в одному tailnet.

```yaml
# deploy/inventory.yml
dcs:
  - { name: dc-a,   host: <tailscale ip VM dc-a>, port_prefix: 1 }
  - { name: dc-b,   host: <tailscale ip VM dc-b>, port_prefix: 2 }
  - { name: dc-c,   host: <tailscale ip VM dc-c>, port_prefix: 3 }
  - { name: client, host: <tailscale ip ноутбука>, port_prefix: 4, db: false }
```

### Створення VM (portal.azure.com)

1. **Бюджет:** Cost Management, Budgets: 100 USD, сповіщення на пошту при 25 %, 50 %, 80 %.
2. **Resource group** `uz-booking`: після захисту видаляється разом з усім вмістом.
3. **Регіони:** дозволені для студентської підписки видно в Policy, Assignments, "Allowed locations". Беремо європейські (Poland Central, North Europe, West Europe, Germany West Central), бажано різні для кожного DC: тоді затримка між DC справжня. Регіон за замовчуванням може бути далеким (South Africa North), його треба змінити. Ліміт студентської підписки близько 6 vCPU на регіон.
4. **Три VM** (Virtual machines, Create):

   | Параметр | Значення |
   |---|---|
   | Image | Ubuntu Server 24.04 LTS (x64) |
   | Size | **B2as_v2** (2 vCPU, 8 ГБ, ≈ 71 USD/міс, ≈ 0.10 USD/год). B2ms у списку "Retiring soon" і недоступний |
   | Name | `dc-a`, `dc-b`, `dc-c` |
   | Authentication | SSH public key, користувач `azureuser` |
   | Inbound ports | лише SSH (22). Порти застосунку відкривати не треба: трафік іде через Tailscale |
   | Disk | Standard SSD, 64 ГБ |
   | Management | Auto-shutdown, наприклад о 23:00 |

   B-серія burstable: під тривалим навантаженням (довгий k6) кредити CPU закінчуються і VM сповільнюється, що спотворює експерименти. Тоді Resize на D2as_v5 або D2s_v3 (2 vCPU, 8 ГБ, не burstable, ціна близька). Якщо 8 ГБ мало, B4as_v2 (16 ГБ), удвічі дорожче. Resize = перезапуск VM.

### Налаштування кожної VM

```bash
ssh azureuser@<public ip>
# Tailscale: кроки для Ubuntu з розділу "Встановлення Tailscale"
sudo tailscale up --hostname=dc-a          # dc-b, dc-c
sudo apt-get install -y git make python3-venv chrony
git clone <repo> final_project && cd final_project
```

Контейнери: на Ubuntu у S13 працював Docker з обгортками гілки `ubuntu_support` (другий ПК); на VM так само. Далі той самий `deploy/inventory.yml` на всіх хостах і чекліст вище: `make check-host INVENTORY=deploy/inventory.yml` (firewalld на Ubuntu немає, той FAIL очікуваний; ufw на Azure-образі вимкнено). На dc-c резервуємо порти (пункт 7 чекліста).

### Запуск

```bash
# на кожній VM
make down-v INVENTORY=deploy/inventory.yml          # лише перед першим запуском: старі адреси в томах
make up HOST=dc-a INVENTORY=deploy/inventory.yml    # dc-b, dc-c на своїх VM

# на ноутбуці (клієнт)
make bootstrap-multi INVENTORY=deploy/inventory.yml
make seed INVENTORY=deploy/inventory.yml
make smoke LOAD_DC=dc-a INVENTORY=deploy/inventory.yml
```

У браузері ноутбука:

- gateway кожного DC: `http://<tailscale ip DC>:<префікс>8080` (dc-a 18080, dc-b 28080, dc-c 38080);
- Grafana: DC з роллю obs (`python3 deploy/plan.py deploy/inventory.yml --role obs`), порт `<префікс>3000`.

### Гроші

- 3 × B2as_v2 ≈ 0.30 USD/год, 100 USD вистачає на ≈ 330 год роботи.
- **Коли VM не потрібні, Stop у порталі** (стан "Stopped (deallocated)"): обчислення не тарифікуються, лише диски. `shutdown` зсередини VM не звільняє ресурси, оплата йде далі.
- Після захисту видалити resource group.

## Запасний вузол, якщо когось не буде

Якщо потрібна страховка, яка не залежить від людей, можна додати вузол у безкоштовній хмарі. Найщедріший відомий мені варіант: Oracle Cloud Always Free з ARM-віртуалками, сумарно до 4 ядер і 24 ГБ RAM. **Це не перевірено**, ліміти треба звірити на сайті Oracle. Відомі нюанси: при реєстрації просять картку, а вільних ARM-ресурсів у популярних регіонах буває не дістати.

Такий вузол входить у Tailscale і може бути arbiter-ом Mongo, standby для шардів або повноцінним DC.
