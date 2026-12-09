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
   echo 'net.ipv4.ip_local_reserved_ports = 33000,35432,36379,37017,38010,38020,38030,38040,38050,38060,38070,38080,38090,39090,39092,39187,39216,39644,39882' | sudo tee /etc/sysctl.d/90-uz.conf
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

Покрокова інструкція: від створення VM до працюючого UI. Ціни й розміри з порталу Azure for Students станом на 2026-12-08. **На справжніх VM ще не перевірено**, усе, що не збіглося, дописуйте сюди.

Схема: три VM (dc-a, dc-b, dc-c) несуть усі ролі з БД, ноутбук лише клієнт (`db: false`, ролі hostmon і load). На ноутбуці нічого не піднімається: з нього запускаються `make bootstrap-multi`, `make seed`, k6 і відкриваються UI та Grafana. Усі хости в одному tailnet, трафік між ними йде лише через Tailscale.

### 1. Підписка, бюджет, регіони

1. **Бюджет:** Cost Management, Budgets: 100 USD, сповіщення на пошту при 25 %, 50 %, 80 %.
2. **Resource group** `uz-booking`: після захисту видаляється разом з усім вмістом.
3. **Дозволені регіони.** Студентська підписка дозволяє лише кілька регіонів; інший регіон дає помилку `RequestDisallowedByAzure` на всіх ресурсах (так було з West Europe). Список: Policy, Assignments, призначення на кшталт "Allowed resource deployment regions", Parameters, `listOfAllowedLocations`. Або в Cloud Shell:

   ```bash
   az policy assignment list --query "[].parameters.listOfAllowedLocations.value" -o json
   ```

   Беремо три різні європейські регіони з цього списку (затримка між DC тоді справжня). Якщо європейських менше трьох, два DC в одному регіоні теж годяться: ліміт близько 6 vCPU на регіон, VM по 2 vCPU.

### 2. Три VM (Virtual machines, Create)

| Параметр | Значення |
|---|---|
| Resource group, Region | `uz-booking`, дозволений регіон (крок 1.3) |
| Availability options | Availability zone; зону, яку радить Azure (у вибраній може не бути місця під розмір), або "No infrastructure redundancy required". Для проєкту зона не важлива |
| Security type | Trusted launch |
| Image | Ubuntu Server 24.04 LTS, x64 Gen2 |
| Size | **Standard_B2s_v2** (2 vCPU, 8 ГБ, 0.096 USD/год) або B2as_v2 (те саме на AMD) |
| Name | `dc-a`, `dc-b`, `dc-c` |
| Authentication | SSH public key, користувач `azureuser`, "Use existing public key": вміст `~/.ssh/id_ed25519.pub` ноутбука (немає ключа: `ssh-keygen -t ed25519`). Один ключ на всі три VM |
| Public inbound ports | Allow selected ports: SSH (22). Порти застосунку не відкривати |
| Disks | OS disk 64 ГБ, Standard SSD, "Delete with VM" |
| Networking | за замовчуванням; NIC network security group: Basic (не None) |
| Management | Auto-shutdown, наприклад о 03:00 |

B-серія burstable: під тривалим навантаженням (довгий k6) кредити CPU закінчуються і VM сповільнюється, що спотворює експерименти. Тоді Resize на D2as_v5 або D2s_v3 (2 vCPU, 8 ГБ, без кредитів, ціна близька). Resize = перезапуск VM.

**Безпека.** Network security group стоїть перед VM, поза нею, і пропускає з інтернету лише 22. Docker публікує порти на 0.0.0.0 повз ufw, тож захищає саме NSG: правило "Any port" не додавати. Перевірка з ноутбука після запуску: `nc -zv -w 3 <public ip> 19090` має дати timeout, `nc -zv -w 3 <public ip> 22` з'єднання. Якщо `make check-host` показує `tailscale ping ... через relay: DERP` і повторний `tailscale ping` не переходить на `via <ip>:41641`, додати inbound правило UDP 41641 з Any: відповідає лише Tailscale (шифрування, ключі tailnet), а relay додає затримку і ріже пропускну здатність. Коли Tailscale працює, SSH можна робити на 100.x, а правило 22 видалити (запасний вхід: Serial console або Run command у порталі).

### 3. Налаштування кожної VM (один раз)

```bash
ssh azureuser@<public ip>

# Tailscale: відкриє посилання входу в tailnet, підтвердити на ноутбуці
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --hostname=dc-a                 # dc-b, dc-c
tailscale ip -4                                    # 100.x.y.z для inventory

# пакети і Docker (Python 3.12 в Ubuntu 24.04 підходить, PyYAML з apt)
sudo apt-get update
sudo apt-get install -y git make python3-venv python3-yaml chrony docker.io docker-compose-v2
sudo usermod -aG docker $USER
exit                                               # перелогін, щоб діяла група docker
```

Після повторного входу:

```bash
docker compose version                             # v2.x
chronyc tracking | grep "System time"              # розбіжність у мілісекундах
git clone -b ubuntu_support https://github.com/Alhaff/distrubuted_system_final_project.git final_project
cd final_project
make plan-check && make venv                       # plan-check тут на inventory.local.yml, попередження про клієнта очікуване
```

`make` сам вмикає Docker-обгортки (`deploy/docker/`), якщо `podman-compose` немає. Роль hostmon на Docker не запускається, панелі ресурсів контейнерів у Grafana для VM порожні.

Сон на VM не буває, але FAIL `сон` у `check-host` прибирає `sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target`. FAIL про podman rootless і podman.socket на Docker очікувані (hostmon на Docker не запускається).

**Лише на dc-c:** порти 3xxxx лежать в ефемерному діапазоні, їх резервуємо (пункт 7 чекліста вище):

```bash
echo 'net.ipv4.ip_local_reserved_ports = 33000,35432,36379,37017,38010,38020,38030,38040,38050,38060,38070,38080,38090,39090,39092,39187,39216,39644,39882' | sudo tee /etc/sysctl.d/90-uz.conf
sudo sysctl --system
```

**Необов'язково:** образи заздалегідь, щоб перший `make up` був швидшим (потрібно щонайменше 8 ГБ вільного місця):

```bash
for i in citusdata/citus:14.2.0 grafana/grafana:12.3.0 grafana/k6:1.4.2 library/mongo:8.0 library/nginx:1.27-alpine \
         library/redis:7.4-alpine percona/mongodb_exporter:0.47.1 prom/prometheus:v3.5.0 redpandadata/redpanda:v25.3.18; do
  docker pull -q docker.io/$i; done
docker pull -q quay.io/prometheuscommunity/postgres-exporter:v0.17.1
```

Образи сервісів (`uz-*:dev`) збирає перший `make up`.

### 4. Ноутбук-клієнт

Tailscale (розділ "Встановлення Tailscale"), `sudo tailscale up --hostname=client`, репозиторій на тій самій гілці і `make venv`. Коли відомі всі чотири адреси 100.x, редагуємо `deploy/inventory.yml` **один раз на ноутбуці**:

```yaml
# deploy/inventory.yml
dcs:
  - { name: dc-a,   host: <tailscale ip VM dc-a>, port_prefix: 1 }
  - { name: dc-b,   host: <tailscale ip VM dc-b>, port_prefix: 2 }
  - { name: dc-c,   host: <tailscale ip VM dc-c>, port_prefix: 3 }
  - { name: client, host: <tailscale ip ноутбука>, port_prefix: 4, db: false }
```

і роздаємо той самий файл на VM:

```bash
python3 deploy/plan.py deploy/inventory.yml --check          # "правила виконано", без попередження про клієнта
for h in <ip dc-a> <ip dc-b> <ip dc-c>; do scp deploy/inventory.yml azureuser@$h:final_project/deploy/; done
```

Розкладка ролей для 3 VM і клієнта: dc-a edge, shard-1-primary, shard-2-standby, coord-standby, mongo; dc-b edge, shard-2-primary, shard-1-standby, mongo; dc-c edge, coord, mongo, events, services, obs (Prometheus, Grafana); client load.

### 5. Запуск

```bash
# на кожній VM
cd final_project
make check-host INVENTORY=deploy/inventory.yml     # FAIL про firewalld і podman на Ubuntu очікувані
make down-v INVENTORY=deploy/inventory.yml         # лише перед першим запуском або після зміни адрес: старі адреси в томах
make up HOST=dc-a INVENTORY=deploy/inventory.yml   # dc-b, dc-c на своїх VM; перший раз збирає образи
```

```bash
# на ноутбуці, коли всі три VM підняті
make bootstrap-multi INVENTORY=deploy/inventory.yml          # Citus, rs0, Redpanda з адресами 100.x
make seed INVENTORY=deploy/inventory.yml                     # станції й рейси з data/osm/, без мережі
BASE=http://<ip dc-a>:18080 make smoke LOAD_DC=client INVENTORY=deploy/inventory.yml
```

У клієнта немає edge, тому k6 потрібна адреса DC у `BASE` (інакше вона береться з `EDGE_PORT` клієнта, якого немає).

У браузері ноутбука:

- UI: `http://<ip будь-якого DC>:<префікс>8080/ui/` (dc-a 18080, dc-b 28080, dc-c 38080), кнопка "Під капотом" показує стан DC і сховищ;
- Grafana: DC з роллю obs (`python3 deploy/plan.py deploy/inventory.yml --role obs`), порт `<префікс>3000`.

### 6. Оновлення коду на VM

```bash
cd final_project
git checkout -- deploy/hosts deploy/inventory.yml   # згенеровані і роздані файли, інакше pull може конфліктувати
git pull
scp ... deploy/inventory.yml                        # з ноутбука ще раз, якщо файл на VM повернувся до версії з git
make up HOST=dc-a INVENTORY=deploy/inventory.yml UP_FLAGS=--force-recreate
```

Після зміни лише `infra/nginx/nginx.conf.template`: `docker restart dc-a_nginx_1`. Ручний `nginx -s reload` з власним envsubst ламає `auth_request` (STATUS.md, S14a).

### 7. Демо: вхід на ноутбуці і кнопки "відрізати DC"

Для показу аварії сторінку відкриваємо не через nginx одного DC, а через вхід на ноутбуці. Він замінює GeoDNS:
коли DC відрізано, запити йдуть в інший DC, і сторінка працює далі. Обидва процеси слухають лише 127.0.0.1,
ззовні їх не видно.

```bash
tools/demo_entry.sh up          # nginx у podman (uz-demo-entry), http://127.0.0.1:48080/ui/
python3 tools/demo_ctl.py       # контролер кнопок на 127.0.0.1:48090, в окремому терміналі
tools/demo_entry.sh down        # зупинити вхід
```

- Вхід роздає UI прямо з `ui/` репозиторію: зміни у файлах видно після оновлення сторінки.
- `/api/` іде в `ENTRY_DC` (за замовчуванням dc-a, `ENTRY_DC=dc-b tools/demo_entry.sh up`). Якщо DC не прийняв
  з'єднання за 1 с або відповів 502/504, запит іде в dc-b або dc-c, а DC вважається мертвим на 10 с.
  Хто обслужив запит, видно в журналі панелі (X-Served-DC).
- Кнопки з'являються в панелі "Під капотом" біля dc-a і dc-b, лише коли сторінку відкрито через вхід і запущено
  контролер. Без контролера сторінка працює, кнопок немає. dc-c не відрізається: там coordinator Citus.
- **Відрізати** (близько 50 с): iptables DROP на tailscale0 VM, як в E7, але ssh з ноутбука лишається відкритим;
  потім sync off і failover шардів цього DC в інший DC.
- **Повернути** (близько 2 хв): мережа назад, стара база стає standby, sync on, плановий failover повертає
  primary шарда в його DC, тож наступне відрізання знову втрачає лише один шард.
- Страховка: правила на VM знімаються самі через 15 хв (`SAFETY_S`), навіть якщо ноутбук зник.
- Без UI те саме: `tools/demo_dc.sh cut dc-a`, `tools/demo_dc.sh heal dc-a`, `tools/demo_dc.sh state`.
  Логи кроків: `~/.cache/uz-demo/`.
- Кнопки справді ламають DC на VM. Перед демо 2-3 сухі прогони, під час експериментів не натискати.

### 8. Публічна сторінка (необов'язково)

Назовні публікуємо лише nginx одного DC: він віддає UI і `/api/`, а Prometheus, Grafana і БД лишаються закритими.

- **Tailscale Funnel** (рекомендовано): HTTPS, NSG не змінюється.

  ```bash
  sudo tailscale funnel --bg 18080        # на dc-a; перший раз дасть посилання увімкнути HTTPS і Funnel в адмін-консолі
  tailscale funnel status                 # публічна адреса https://dc-a.<tailnet>.ts.net
  sudo tailscale funnel --bg 18080 off    # закрити
  ```

  Перевірити, що nginx бачить справжній IP відвідувача, а не 127.0.0.1 (інакше ліміт 50 запитів/с на IP стає спільним для всіх).
- **Або порт у NSG:** inbound TCP 18080 з Any, сторінка `http://<public ip>:18080/ui/`. Лише HTTP.

Під час експериментів публічний доступ закриваємо, щоб чужий трафік не змішувався з вимірами; після показу `make seed` повертає дані.

### 9. Гроші

- 3 VM ≈ 0.29 USD/год, 100 USD вистачає на ≈ 340 год роботи.
- **Коли VM не потрібні, Stop у порталі** (стан "Stopped (deallocated)"): обчислення не тарифікуються. `shutdown` зсередини VM не звільняє ресурси, оплата йде далі. Auto-shutdown теж робить deallocate, але це запасний варіант.
- У стані deallocated платимо лише за диски (≈ 5 USD/міс кожен) і статичні публічні IP (≈ 3.6 USD/міс кожен), разом ≈ 26 USD/міс за три VM. Диск, образи, томи, адреса 100.x і публічний IP зберігаються, inventory міняти не треба.
- Звичайна сесія: Start трьох VM (1-2 хв), `make up` на кожній, робота з ноутбука, Stop трьох VM.
- Після захисту видалити resource group `uz-booking`.

## Запасний вузол, якщо когось не буде

Якщо потрібна страховка, яка не залежить від людей, можна додати вузол у безкоштовній хмарі. Найщедріший відомий мені варіант: Oracle Cloud Always Free з ARM-віртуалками, сумарно до 4 ядер і 24 ГБ RAM. **Це не перевірено**, ліміти треба звірити на сайті Oracle. Відомі нюанси: при реєстрації просять картку, а вільних ARM-ресурсів у популярних регіонах буває не дістати.

Такий вузол входить у Tailscale і може бути arbiter-ом Mongo, standby для шардів або повноцінним DC.
