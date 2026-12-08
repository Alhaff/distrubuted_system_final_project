# UZ Booking

Сервіс бронювання квитків під піковим навантаженням: кілька DC, Citus, MongoDB rs0, Redpanda.
Документи: `PLAN.md`, `ARCHITECTURE.md`, `helper.md` (кілька DC), `contracts/`, `STATUS.md`.

## Підготовка хоста (один раз)

Fedora, rootless Podman, podman-compose, Python >= 3.12. Хост лише з Docker (Ubuntu): `deploy/docker/README.md`. Повний чекліст: `helper.md`, розділ "Чекліст налаштування кожного хоста". Три DC на VM Azure і ноутбук-клієнт: `helper.md`, розділ "DC на віртуалках Azure".

```bash
systemctl --user enable --now podman.socket          # роль hostmon (make up робить це сам)
# порти dc-c в ефемерному діапазоні: резервуємо назавжди (список друкує make check-host)
echo 'net.ipv4.ip_local_reserved_ports = 33000,35432,36379,37017,38010,38020,38030,38040,38050,38060,38070,38080,38090,39090,39092,39187,39216,39644' \
  | sudo tee /etc/sysctl.d/90-uz.conf && sudo sysctl --system
make check-host INVENTORY=deploy/inventory.yml       # має бути "усе OK"
```

## Запуск на одному ноутбуці

```bash
make reset && make seed                              # усі DC з deploy/inventory.local.yml
make smoke                                           # k6 + Invariant Checker + projection_check
make run15                                           # 15 хв regions.js у фоні, results/M2/summary.md
```

## Запуск з адресами хостів (M3, S12)

`deploy/inventory.yml`: `host` кожного DC = адреса хоста (`tailscale ip -4`, на одному ноутбуці його LAN-адреса).
Якщо адреса змінилась, виправити інвентар і перестворити стенд (`make down-v`).

```bash
make up HOST=dc-a INVENTORY=deploy/inventory.yml     # кожен DC на своєму хості (на одному: всі три по черзі)
make bootstrap-multi INVENTORY=deploy/inventory.yml  # з будь-якого хоста: чекає БД, citus_add_node, rs0, edge, obs
make seed INVENTORY=deploy/inventory.yml
make smoke INVENTORY=deploy/inventory.yml LOAD_DC=dc-b   # через edge кожного DC
make env-report net-report INVENTORY=deploy/inventory.yml   # на кожному хості, results/environment.md і network.md
make run15 INVENTORY=deploy/inventory.yml RUN15_OUT=results/M3 SKIP_RESET=1
```
