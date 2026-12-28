# MMA-VIE developer commands. See README.md.
PY ?= python3
DB ?= postgresql://postgres@127.0.0.1:5432/mmavie

.PHONY: install lint test test-speech eval console-install console-test console-dev up down smoke local local-stop migrate

install:            ## install shared kit + dev tools into the current environment
	$(PY) -m pip install -e packages/mmavie-common "psycopg[binary,pool]==3.2.3" -r requirements-dev.txt
	$(PY) -m pip install -r services/speech/requirements-test.txt

lint:
	ruff check .

test:               ## unit + contract tests (set MMAVIE_TEST_DATABASE_URL for DB tests)
	$(PY) -m pytest

test-speech:
	cd services/speech && $(PY) -m pytest -q

eval:               ## bot training/eval scenarios, offline (scripted bot); --live for real Claude
	$(PY) scripts/eval_conversations.py

console-install:
	cd console && npm ci --no-audit --no-fund

console-test:       ## console unit tests + TypeScript typecheck
	cd console && npm test && npm run typecheck

console-dev:        ## dual-mode Console on 0.0.0.0:3000 (proxies /api/* to local V2 services)
	cd console && npm run dev

up:                 ## full dev stack in Docker (CPU, fake models)
	docker compose up -d --build

down:
	docker compose down

smoke:              ## end-to-end checks against a running stack
	$(PY) scripts/smoke.py

local:              ## dev stack as local processes (no Docker); needs Postgres at $(DB)
	MMAVIE_DATABASE_URL=$(DB) scripts/run-local.sh start

local-stop:
	scripts/run-local.sh stop

migrate:
	MMAVIE_DATABASE_URL=$(DB) $(PY) db/migrate.py
