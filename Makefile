.PHONY: help
default: help

help: ## Display this help screen
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
install: ## Install dependencies (needs uv: https://docs.astral.sh/uv/)
	uv sync
serve: ## Run the web app on http://127.0.0.1:8006 (its database is made or upgraded if needed)
	uv run ptili serve --reload
seed: ## Create or upgrade the database and load the content files
	uv run ptili seed
check-content: ## Validate the content files
	uv run ptili check-content
migrate: ## Upgrade the database schema
	uv run ptili migrate
reset: ## Delete the database and all progress (asks first)
	uv run ptili reset
test: ## Run the test suite
	uv run pytest
coverage: ## Run the tests and report coverage (HTML report in htmlcov/)
	uv run pytest --cov --cov-report=term --cov-report=html
lint: ## Apply the linter
	uv run ruff check --fix
format: ## Format the code
	uv run ruff format
check: ## Lint, format check and tests (no changes made)
	uv run ruff check && uv run ruff format --check && uv run pytest
