# UZ Booking: розгортання. Кожен DC = окремий compose-проєкт (contracts/roles.md).
#   make up-local          усі DC з deploy/inventory.local.yml на цьому хості
#   make up HOST=dc-a      один DC на своїй машині (інвентар INVENTORY=deploy/inventory.yml)
#   make down              зупинити й видалити всі DC-проєкти інвентаря
#   make ps                стан контейнерів усіх DC
#   make check-local       curl edge кожного DC
#   make test-booking      pytest Booking API проти ролі pg у dc-a (PG_ADDR=127.0.0.1:15432)

INVENTORY ?= deploy/inventory.local.yml
PLAN      := python3 deploy/plan.py
COMPOSE   := podman-compose
PG_ADDR   ?= 127.0.0.1:15432

.PHONY: plan up-local up down ps check-local venv test-booking

plan:
	$(PLAN) $(INVENTORY)

up-local: INVENTORY = deploy/inventory.local.yml
up-local: plan
	@set -e; for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  echo "== $$dc"; \
	  $(COMPOSE) -p $$dc --env-file deploy/hosts/$$dc.env $$($(PLAN) $(INVENTORY) --files $$dc) up -d; \
	done

up: plan
	@test -n "$(HOST)" || { echo "вкажи HOST=dc-a"; exit 1; }
	$(COMPOSE) -p $(HOST) --env-file deploy/hosts/$(HOST).env $$($(PLAN) $(INVENTORY) --files $(HOST)) up -d

down:
	@for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  echo "== $$dc"; \
	  test -f deploy/hosts/$$dc.env || continue; \
	  $(COMPOSE) -p $$dc --env-file deploy/hosts/$$dc.env $$($(PLAN) $(INVENTORY) --files $$dc) down; \
	done

ps:
	podman ps -a --filter 'name=^dc-' --format '{{.Names}}\t{{.Status}}\t{{.Ports}}'

check-local:
	@for dc in $$($(PLAN) $(INVENTORY) --list); do \
	  port=$$(grep '^EDGE_PORT=' deploy/hosts/$$dc.env | cut -d= -f2); \
	  printf '%s :%s ' $$dc $$port; curl -s -o /dev/null -w '%{http_code}\n' http://localhost:$$port/; \
	done

venv:
	test -d .venv || python3 -m venv .venv
	.venv/bin/pip install -q -r services/booking_api/requirements-dev.txt

test-booking: venv
	cd services/booking_api && PG_ADDR=$(PG_ADDR) ../../.venv/bin/pytest -q
