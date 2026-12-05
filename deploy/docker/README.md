# Запуск на Docker (хост без Podman)

Основне середовище проєкту: Fedora, rootless Podman, podman-compose. На хості, де є лише Docker
(наприклад, Ubuntu 22.04 з Docker Engine і `docker compose` v2), `make` сам вмикає обгортки з `deploy/docker/bin`,
якщо `podman-compose` не знайдено. Примусово: `make <ціль> UZ_RUNTIME=docker`.

## Що роблять обгортки

| Файл | Що робить |
|---|---|
| `bin/podman-compose` | `docker compose --compatibility` (імена `<dc>_<сервіс>_1`, як у podman-compose); пропускає роль hostmon; кожному сервісу додає `extra_hosts: host.containers.internal:host-gateway` |
| `bin/podman` | `docker` з тими самими аргументами; мітка `io.podman.compose.project` замінюється на `com.docker.compose.project`; `container exists` через `docker container inspect` |
| `bin/python3` | перший Python >= 3.12 з PyYAML і venv (`UZ_PYTHON`, `python3.14`..`python3.12`, conda-середовище `uz`, системний) |
| `activate` | `source deploy/docker/activate`: обгортки в PATH оболонки, щоб `tools/*.sh` працювали без make |

## Підготовка хоста (один раз)

```bash
docker compose version                      # v2, користувач у групі docker
conda create -y -n uz python=3.14 pyyaml    # або будь-який Python >= 3.12 з pyyaml (UZ_PYTHON=/шлях/python3)
make plan-check && make venv
# необов'язково: резерв портів dc-c в ефемерному діапазоні (README.md, "Підготовка хоста")
```

Вільного місця на диску потрібно щонайменше 8 ГБ (образи Citus, Mongo, Redpanda, Grafana, k6 і 8 образів сервісів).

## Відмінності від Podman

- Роль hostmon (prometheus-podman-exporter) не запускається: Docker не має API libpod. Панелі "Ресурси контейнерів"
  у Grafana порожні, target у Prometheus у стані down.
- Docker не rootless: файли, які k6 пише в `results/`, належать root (читати можна, видаляти через `sudo` або контейнер).
- `make check-host` орієнтований на Fedora і Podman, частина рядків буде FAIL; на запуск це не впливає.
