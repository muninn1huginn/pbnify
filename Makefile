# PBNify: the everyday commands. `make` (or `make help`) lists them. The work is done by the scripts they call:
# install.sh, deploy.sh, deploy/ci/server-deploy.sh, deploy/bundle.sh.
SHELL := /bin/bash
.DEFAULT_GOAL := help
COMPOSE := docker compose
s ?=

.PHONY: help install check deploy update status logs shell admin backup restore bundle test lint dev

help: ## this list
	@source deploy/lib/ui.sh && ui_banner "make <command>"
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[38;5;72m%-10s\033[0m %s\n", $$1, $$2}' \
		| { [ -t 1 ] && [ -z "$$NO_COLOR" ] && cat || sed 's/\x1b\[[0-9;]*m//g'; }
	@echo

## --- on a server ---
install: ## guided install on this machine: checks, questions, then deploy (./install.sh)
	@./install.sh
check: ## only the checks: is this machine ready for PBNify?
	@./install.sh --check
deploy: ## build and restart with the same settings (./deploy.sh)
	@./deploy.sh
update: ## the newest main: dump, deploy, check, roll back on failure
	@git fetch --quiet origin main && deploy/ci/server-deploy.sh "$$(git rev-parse origin/main)"
status: ## every service: state and health
	@$(COMPOSE) ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
logs: ## follow the logs (all, or one: make logs s=web)
	@$(COMPOSE) logs -f --tail=100 $(s)
shell: ## a Django shell in the web container
	@$(COMPOSE) exec web python manage.py shell
admin: ## create an admin account
	@$(COMPOSE) exec web python manage.py createsuperuser
backup: ## a database dump now, into var/backups/
	@deploy/bundle.sh dump
restore: ## replace the database with a dump: make restore f=var/backups/….dump
	@test -n "$(f)" || { echo "which dump? make restore f=<file>"; exit 2; }
	@deploy/bundle.sh restore "$(f)"
bundle: ## everything another host needs (dump, .env, keys), for ./install.sh --from
	@deploy/bundle.sh create

## --- developing ---
test: ## the test suite on a throwaway PostgreSQL, as CI runs it
	@docker run -d --rm --name pbn-test-pg -e POSTGRES_USER=pbnify -e POSTGRES_PASSWORD=pbnify -e POSTGRES_DB=pbnify \
		-p 127.0.0.1:55432:5432 postgres:16 >/dev/null
	@until docker exec pbn-test-pg pg_isready -U pbnify -q 2>/dev/null; do sleep 1; done
	@DATABASE_URL=postgres://pbnify:pbnify@127.0.0.1:55432/pbnify uv run pytest -n auto -p no:cacheprovider; \
		rc=$$?; docker stop pbn-test-pg >/dev/null; exit $$rc
lint: ## ruff and the frontend's types
	@uv run ruff check . && uv run ruff format --check . && (cd frontend && npm run -s lint)
dev: ## the console locally on :8000 with fake providers (no Celery, no Redis)
	@export DJANGO_DEBUG=1 RATE_LIMIT_BACKEND=memory CELERY_TASK_ALWAYS_EAGER=1 && uv sync -q \
		&& uv run python manage.py migrate -v0 && uv run python manage.py seed_fake \
		&& (cd frontend && npm ci --no-fund --no-audit -s && npm run -s build) \
		&& uv run python manage.py runserver --noreload 0.0.0.0:8000
