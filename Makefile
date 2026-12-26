.PHONY: install dev serve seed check-content migrate test coverage lint format reset

install:  ## Install dependencies (needs uv: https://docs.astral.sh/uv/)
	uv sync

dev:  ## Run the app with auto-reload at http://127.0.0.1:8006
	uv run uvicorn ptili.main:app --reload --host 127.0.0.1 --port 8006

serve:  ## Serve the app without auto-reload (creates or upgrades its database if needed)
	uv run ptili serve

seed:  ## Create/upgrade the database and load the content files
	uv run ptili seed

check-content:  ## Validate the content files
	uv run ptili check-content

migrate:  ## Upgrade the database schema
	uv run ptili migrate

test:
	uv run pytest

coverage:  ## Run the tests and report coverage (HTML report in htmlcov/)
	uv run pytest --cov --cov-report=term --cov-report=html

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

reset:  ## Delete the database and all progress (asks first)
	uv run ptili reset
