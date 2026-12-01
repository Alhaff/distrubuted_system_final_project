# UZ Booking: розгортання. Кожен DC = окремий compose-проєкт (contracts/roles.md).
#   make up-local          усі DC з deploy/inventory.local.yml на цьому хості
#   make up HOST=dc-a      один DC на своїй машині (інвентар INVENTORY=deploy/inventory.yml)
#   make down              зупинити й видалити всі DC-проєкти інвентаря
#   make reset             down з томами (дані PG, Mongo, Prometheus) і up-local
#   make ps                стан контейнерів усіх DC
#   make check-local       curl edge кожного DC
#   make smoke             curl /healthz усіх HTTP-сервісів усіх DC
#   make seed              data/seed.py у PG dc-a і Mongo dc-a (SEED_ARGS, за замовчуванням --truncate)
#   make test-booking      pytest Booking API проти ролі pg у dc-a (PG_ADDR=127.0.0.1:15432)
#   make test-services     pytest Payment Mock і Hold Expirer
#   make test-search       pytest Search API (сам робить малий seed у Mongo-базу uz_test)
# Образи сервісів (uz-*:dev) збираються в up (--build, кеш шарів), але podman-compose
# не перестворює контейнер з незмінним конфігом: після зміни коду make up-local UP_FLAGS=--force-recreate.

INVENTORY ?= deploy/inventory.local.yml
PLAN      := python3 deploy/plan.py
COMPOSE   := podman-compose
PG_ADDR   ?= 127.0.0.1:15432
MONGO_ADDR ?= 127.0.0.1:17017
SEED_ARGS ?= --truncate

.PHONY: plan up-local up down down-v reset ps check-local smoke seed venv test-booking test-services test-search

plan:
	$(PLAN) $(INVENTORY)

up-local: INVENTORY = deploy/inventory.local.yml
up-local: plan
	@set -e; for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  echo "== $$dc"; \
	  $(COMPOSE) -p $$dc --env-file deploy/hosts/$$dc.env $$($(PLAN) $(INVENTORY) --files $$dc) up -d --build $(UP_FLAGS); \
	done

up: plan
	@test -n "$(HOST)" || { echo "вкажи HOST=dc-a"; exit 1; }
	$(COMPOSE) -p $(HOST) --env-file deploy/hosts/$(HOST).env $$($(PLAN) $(INVENTORY) --files $(HOST)) up -d --build $(UP_FLAGS)

down:
	@for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  echo "== $$dc"; \
	  test -f deploy/hosts/$$dc.env || continue; \
	  $(COMPOSE) -p $$dc --env-file deploy/hosts/$$dc.env $$($(PLAN) $(INVENTORY) --files $$dc) down $(DOWN_FLAGS); \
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

smoke:
	@sh deploy/smoke.sh $$($(PLAN) $(INVENTORY) --list)

# З хоста члени rs0 (host.containers.internal) не резолвляться, тому directConnection до MONGO_ADDR
seed: venv
	PG_ADDR=$(PG_ADDR) MONGO_RS_MEMBERS=$(MONGO_ADDR) MONGO_DIRECT=1 .venv/bin/python data/seed.py $(SEED_ARGS)

venv:
	test -d .venv || python3 -m venv .venv
	.venv/bin/pip install -q -r services/booking_api/requirements-dev.txt \
	  -r services/payment_mock/requirements-dev.txt -r services/hold_expirer/requirements-dev.txt \
	  -r services/search_api/requirements-dev.txt

test-booking: venv
	cd services/booking_api && PG_ADDR=$(PG_ADDR) ../../.venv/bin/pytest -q

test-services: venv
	cd services/payment_mock && ../../.venv/bin/pytest -q
	cd services/hold_expirer && PG_ADDR=$(PG_ADDR) ../../.venv/bin/pytest -q

test-search: venv
	cd services/search_api && MONGO_RS_MEMBERS=$(MONGO_ADDR) MONGO_DIRECT=1 ../../.venv/bin/pytest -q
