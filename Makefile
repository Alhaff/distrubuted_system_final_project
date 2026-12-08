# UZ Booking: розгортання. Кожен DC = окремий compose-проєкт (contracts/roles.md).
#   make up-local          усі DC з deploy/inventory.local.yml на цьому хості
#   make up HOST=dc-a      один DC на своїй машині (інвентар INVENTORY=deploy/inventory.yml)
#   make down              зупинити й видалити всі DC-проєкти інвентаря
#   make reset             down з томами (дані PG, Mongo, Prometheus) і up-local
#   make ps                стан контейнерів усіх DC
#   make check-local       curl edge кожного DC
#   make health            curl /healthz усіх HTTP-сервісів усіх DC
#   make smoke             k6 load/smoke.js через nginx dc-a (RATE, DURATION, FORMAT=json|proto, ADMISSION=on|off)
#                          і tools/invariant_checker.py; ADMISSION=off потребує nginx з ADMISSION=off (up-local)
#   make proto             згенерувати common/booking_pb2.py з contracts/booking.proto (результат у git)
#   make open-sale         k6 load/open_sale.js (S10): RATE (200), DURATION (2m), HOT_TRIPS, FORMAT, ADMISSION; потім
#                          invariant_checker.py --k6-log (квитки з results/open_sale/k6.log проти tickets)
#   make read-only         k6 load/read_only.js: лише пошук і схема вагона
#   make regions           k6 load/regions.js: scenario на кожен DC, FOREIGN_SHARE (S10, E5); checker з --k6-log
#   make ratelimit         k6 load/ratelimit.js: 200 запитів/с з однієї IP, очікуються 429 від limit_req
#   make check-invariants  лише invariant_checker.py проти PG dc-a
#   make projection-check  tools/projection_check.py: availability у Mongo = FREE у seat_inventory (S9, входить у smoke)
#   make test-events       pytest Outbox Relay і Availability Projector (S9)
#   make seed              data/seed.py у PG (coordinator) і PRIMARY rs0 (SEED_ARGS, за замовчуванням --truncate)
#   make test-booking      pytest Booking API проти Citus coordinator (PG_ADDR з plan.py, локально 127.0.0.1:35432)
#   make test-admission    pytest Admission проти Redis черги (REDIS_QUEUE_ADDR з plan.py)
#   make plan-check        перевірити правила розкладки ролей (deploy/plan.py --check)
# S11: спостереження і відмови
#   make check-host        deploy/check_host.sh: чекліст хоста (helper.md), таблиця OK / FAIL, код виходу
#   make run15             M2 у фоні: reset, seed, regions.js 15 хв (RATE 5 на DC, FOREIGN_SHARE 0.2), checker,
#                          рестарти, посилання на дашборд: results/M2/summary.md (лог results/M2/run.log);
#                          RUN15_FG=1 на передньому плані, DURATION, RATE, SKIP_RESET=1
#   make dashboard         перегенерувати infra/grafana/dashboards/uz.json (gen_dashboard.py)
#   tools/chaos.sh stop|pause|unpause|start <контейнер> | dc-down|dc-up <dc> | net-down|net-up (results/chaos.log)
# S12: мультихост (deploy/inventory.yml, кожен учасник: make up HOST=<свій dc> INVENTORY=deploy/inventory.yml)
#   make bootstrap-multi   з будь-якого хоста: чекає БД-ролі всіх DC (PG SELECT 1, Mongo ping за адресами з .env),
#                          citus_add_node, rs.initiate / rs.add, потім events, edge, obs (повторний запуск безпечний)
#   make env-report        блок цього хоста в results/environment.md (CPU, RAM, ОС, podman, образи)
#   make net-report        блок цього хоста в results/network.md (tailscale ping 10 разів до інших, TCP до edge)
# Grafana: GRAFANA_PORT DC з роллю obs (локально 127.0.0.1:33000), дашборд /d/uz-main
# Mongo rs0 (S9): tools/mongo_rs.sh status|primary|add|remove, MONGO_ADDR = поточний PRIMARY з хоста.
# Адреси з хоста (COORD_ADDR, PG_ADDR, MONGO_ADDR, REDIS_ADDR) за замовчуванням з plan.py, host.containers.internal
#   замінено на 127.0.0.1. Citus (S7): tools/join_node.sh <host:port> і tools/drain_node.sh <host:port>,
#   адреса вузла така, як її бачить coordinator (host.containers.internal:35433).
# Реплікація (S8): tools/set_sync.sh on|off, tools/failover.sh <N> (promote standby шарда N, citus_update_node,
#   старий primary назад як standby через pg_basebackup)
#   make test-services     pytest Payment Mock і Hold Expirer
#   make test-search       pytest Search API (сам робить малий seed у Mongo-базу uz_test)
# Образи сервісів (uz-*:dev) збираються в up (--build, кеш шарів), але podman-compose
# не перестворює контейнер з незмінним конфігом: після зміни коду make up-local UP_FLAGS=--force-recreate.

# Хост без Podman (Ubuntu + Docker): обгортки deploy/docker/bin (podman, podman-compose, python3) у PATH,
# роль hostmon пропускається. Примусово: make ... UZ_RUNTIME=docker. Деталі: deploy/docker/README.md
UZ_RUNTIME ?= $(if $(shell command -v podman-compose 2>/dev/null),podman,docker)
ifeq ($(UZ_RUNTIME),docker)
export PATH := $(CURDIR)/deploy/docker/bin:$(PATH)
endif

INVENTORY ?= deploy/inventory.local.yml
PLAN      := $(if $(filter docker,$(UZ_RUNTIME)),$(CURDIR)/deploy/docker/bin/python3,python3) deploy/plan.py
COMPOSE   := podman-compose
# Адреси з хоста беруться з розкладки plan.py (S8: coordinator у dc-c, 127.0.0.1:35432)
comma     := ,
LOCAL      = $(shell $(PLAN) $(INVENTORY) --get $(1) --local)
COORD_ADDR ?= $(call LOCAL,COORD_ADDR)
PG_ADDR   ?= $(COORD_ADDR)
MONGO_MEMBERS ?= $(call LOCAL,MONGO_RS_MEMBERS)
# PRIMARY rs0 на момент виклику (S9: після виборів це може бути будь-який член); рекурсивна змінна,
# обчислюється в рецепті, коли .venv уже є
MONGO_ADDR ?= $(shell MONGO_RS_MEMBERS=$(MONGO_MEMBERS) .venv/bin/python tools/mongo_primary.py)
SEED_ARGS ?= --truncate
REDIS_ADDR ?= $(call LOCAL,REDIS_QUEUE_ADDR)
FORMAT    ?= json
ADMISSION ?= on

.PHONY: bootstrap-multi env-report net-report check-host run15 dashboard podman-socket plan plan-check up-local up down down-v reset ps check-local health smoke ratelimit open-sale read-only regions test-router check-invariants projection-check seed wait-ready venv proto test-booking test-events test-services test-search test-admission

plan:
	$(PLAN) $(INVENTORY)

plan-check:
	$(PLAN) $(INVENTORY) --check

# Роль hostmon (S11) читає сокет Podman користувача
podman-socket:
	@test "$(UZ_RUNTIME)" = docker || systemctl --user is-active -q podman.socket || systemctl --user enable --now podman.socket

up-local: INVENTORY = deploy/inventory.local.yml
up-local: plan podman-socket
	@set -e; for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  echo "== $$dc"; \
	  $(COMPOSE) -p $$dc --env-file deploy/hosts/$$dc.env $$($(PLAN) $(INVENTORY) --files $$dc) up -d --build $(UP_FLAGS); \
	done

up: plan podman-socket
	@test -n "$(HOST)" || { echo "вкажи HOST=dc-a"; exit 1; }
	$(COMPOSE) -p $(HOST) --env-file deploy/hosts/$(HOST).env $$($(PLAN) $(INVENTORY) --files $(HOST)) up -d --build $(UP_FLAGS)

# Після compose down прибираємо ще контейнери (з -v і томи) проєкту за міткою: ролі, яких уже немає
# в розкладці (інший інвентар або plan.py), інакше лишаються сиротами з чужими портами.
down:
	@for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  echo "== $$dc"; \
	  test -f deploy/hosts/$$dc.env || continue; \
	  $(COMPOSE) -p $$dc --env-file deploy/hosts/$$dc.env $$($(PLAN) $(INVENTORY) --files $$dc) down $(DOWN_FLAGS) >/dev/null 2>&1 || true; \
	  podman ps -aq --filter label=io.podman.compose.project=$$dc | xargs -r podman rm -f >/dev/null; \
	  if [ "$(DOWN_FLAGS)" = -v ]; then podman volume ls -q --filter label=io.podman.compose.project=$$dc | xargs -r podman volume rm -f; fi; \
	  podman network rm -f $${dc}_dc >/dev/null 2>&1 || true; \
	done

down-v: DOWN_FLAGS = -v
down-v: down

reset: plan down-v up-local

ps:
	podman ps -a --filter 'name=^dc-' --format '{{.Names}}\t{{.Status}}\t{{.Ports}}'

check-local:
	@for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  port=$$(grep '^EDGE_PORT=' deploy/hosts/$$dc.env | cut -d= -f2); \
	  printf '%s :%s ' $$dc $$port; curl -s -o /dev/null -w '%{http_code}\n' http://localhost:$$port/; \
	done

health:
	@sh deploy/smoke.sh $$($(PLAN) $(INVENTORY) --list)

# k6 у ролі load проєкту LOAD_DC (BASE за замовчуванням http://HOST_ADDR:EDGE_PORT цього DC).
# Контейнер k6 видаляється після прогону (run з прапорцем видалення).
LOAD_DC ?= dc-a
# K6_ARGS: додаткові аргументи k6 run (E6: --out csv=/results/...)
# --console-output: рядки TICKET / PAY_UNKNOWN для invariant_checker.py --k6-log (S10)
K6 = mkdir -p results/$(1) && rm -f results/$(1)/k6.log && RATE=$(RATE) DURATION=$(DURATION) FORMAT=$(FORMAT) ADMISSION=$(ADMISSION) $(COMPOSE) -p $(LOAD_DC) \
	--env-file deploy/hosts/$(LOAD_DC).env -f deploy/roles/load.yml run --rm k6 run --quiet \
	--summary-export=/results/$(1)/summary.json --console-output=/results/$(1)/k6.log $(K6_ARGS) /load/$(1).js

smoke: venv
	$(call K6,smoke)
	@$(MAKE) --no-print-directory check-invariants
	@$(MAKE) --no-print-directory projection-check

ratelimit:
	$(call K6,ratelimit)

open-sale: venv
	-$(call K6,open_sale)
	@PG_ADDR=$(PG_ADDR) .venv/bin/python tools/invariant_checker.py --k6-log results/open_sale/k6.log

read-only:
	$(call K6,read_only)

regions: venv
	-$(call K6,regions)
	@PG_ADDR=$(PG_ADDR) .venv/bin/python tools/invariant_checker.py --k6-log results/regions/k6.log

bootstrap-multi: venv
	@.venv/bin/python tools/bootstrap_multi.py $(INVENTORY)

env-report: venv
	@.venv/bin/python tools/host_report.py env $(INVENTORY)

net-report: venv
	@.venv/bin/python tools/host_report.py net $(INVENTORY)

check-host:
	@deploy/check_host.sh --inventory $(INVENTORY)

dashboard:
	python3 infra/grafana/gen_dashboard.py

# S12: make run15 INVENTORY=deploy/inventory.yml RUN15_OUT=results/M3
RUN15_OUT ?= results/M2
run15:
	@mkdir -p $(RUN15_OUT)
	@export OUT=$(RUN15_OUT) INVENTORY=$(INVENTORY); if [ "$(RUN15_FG)" = 1 ]; then tools/run15.sh 2>&1 | tee $(RUN15_OUT)/run.log; else \
	  nohup tools/run15.sh > $(RUN15_OUT)/run.log 2>&1 & \
	  echo "run15 у фоні (pid $$!): tail -f $(RUN15_OUT)/run.log, підсумок $(RUN15_OUT)/summary.md"; fi

check-invariants: venv
	@PG_ADDR=$(PG_ADDR) .venv/bin/python tools/invariant_checker.py

# S9: availability у Mongo проти seat_inventory у PG (гарячі рейси, PROJECTION_ARGS=--all для всіх)
projection-check: venv
	@PG_ADDR=$(PG_ADDR) MONGO_RS_MEMBERS=$(MONGO_MEMBERS) .venv/bin/python tools/projection_check.py $(PROJECTION_ARGS)

# З хоста члени rs0 (host.containers.internal) не резолвляться, тому directConnection до PRIMARY (MONGO_ADDR)
seed: venv wait-ready
	PG_ADDR=$(PG_ADDR) MONGO_RS_MEMBERS=$(MONGO_ADDR) MONGO_DIRECT=1 .venv/bin/python data/seed.py $(SEED_ARGS)

# Після reset rs0 ініціалізує healthcheck mongo (до ~15 с), тому seed чекає PRIMARY і PG
wait-ready: venv
	@PG_ADDR=$(PG_ADDR) MONGO_RS_MEMBERS=$(MONGO_MEMBERS) .venv/bin/python tools/wait_ready.py

venv:
	test -d .venv || python3 -m venv .venv
	.venv/bin/pip install -q -r services/booking_api/requirements-dev.txt -r services/admission/requirements-dev.txt \
	  -r services/payment_mock/requirements-dev.txt -r services/hold_expirer/requirements-dev.txt \
	  -r services/search_api/requirements-dev.txt -r services/outbox_relay/requirements-dev.txt \
	  -r services/availability_projector/requirements-dev.txt -r services/router/requirements-dev.txt

# S10: router (чисті функції і запит до метаданих Citus через COORD_ADDR)
test-router: venv
	cd services/router && COORD_ADDR=$(COORD_ADDR) ../../.venv/bin/pytest -q

test-booking: venv
	cd services/booking_api && PG_ADDR=$(PG_ADDR) COORD_ADDR=$(COORD_ADDR) MONGO_RS_MEMBERS=$(MONGO_ADDR) \
	  MONGO_DIRECT=1 ../../.venv/bin/pytest -q

# S9: Outbox Relay (PG + фейковий продюсер) і Projector (Mongo uz_test). Запущені relay і projector
# ролі events ставимо на паузу, інакше relay забирав би тестові рядки outbox раніше за тест.
test-events: venv
	@ids=$$(podman ps -q --filter label=com.docker.compose.service=outbox-relay --filter status=running); \
	  test -z "$$ids" || podman pause $$ids >/dev/null; \
	  rc=0; \
	  (cd services/outbox_relay && PG_ADDR=$(PG_ADDR) ../../.venv/bin/pytest -q) || rc=$$?; \
	  (cd services/availability_projector && MONGO_RS_MEMBERS=$(MONGO_ADDR) MONGO_DIRECT=1 \
	    ../../.venv/bin/pytest -q) || rc=$$?; \
	  test -z "$$ids" || podman unpause $$ids >/dev/null; exit $$rc

# Згенеровані файли в git (образ Booking API лише копіює common/); grpcio-tools з requirements-dev
proto: venv
	.venv/bin/python -m grpc_tools.protoc -I contracts --python_out=common --pyi_out=common contracts/booking.proto

test-admission: venv
	cd services/admission && REDIS_QUEUE_ADDR=$(REDIS_ADDR) ../../.venv/bin/pytest -q

test-services: venv
	cd services/payment_mock && ../../.venv/bin/pytest -q
	@# запущений Hold Expirer (роль services) забирав би прострочені holds тестів раніше за тест (S8)
	@ids=$$(podman ps -q --filter label=com.docker.compose.service=hold-expirer --filter status=running); \
	  test -z "$$ids" || podman pause $$ids >/dev/null; \
	  cd services/hold_expirer && PG_ADDR=$(PG_ADDR) ../../.venv/bin/pytest -q; rc=$$?; \
	  test -z "$$ids" || podman unpause $$ids >/dev/null; exit $$rc

test-search: venv
	cd services/search_api && MONGO_RS_MEMBERS=$(MONGO_ADDR) MONGO_DIRECT=1 ../../.venv/bin/pytest -q
