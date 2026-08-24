# quant-engine developer entrypoints.
#
# Every target runs through `uv run`, so no target depends on an activated
# virtualenv being present in the caller's shell.

UV ?= uv
RUN := $(UV) run

.DEFAULT_GOAL := help
.PHONY: help install hooks lint format typecheck test test-fast all clean

help: ## Show available targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[1m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Create the virtualenv and install all dependency groups
	$(UV) sync --all-groups
	@echo
	@echo "Next: cp .env.example .env and fill in your credentials, then 'make hooks'."

hooks: ## Install the pre-commit hooks into the enclosing git repository
	./scripts/install_hooks.sh

lint: ## Lint and check formatting (no writes)
	$(RUN) ruff check src tests scripts
	$(RUN) ruff format --check src tests scripts

format: ## Apply lint fixes and formatting
	$(RUN) ruff check --fix src tests scripts
	$(RUN) ruff format src tests scripts

typecheck: ## Type-check src/ under mypy --strict
	$(RUN) mypy --strict src

test: ## Run the full test suite with coverage
	$(RUN) pytest

test-fast: ## Run the test suite without coverage instrumentation
	$(RUN) pytest --no-cov -p no:randomly

all: lint typecheck test ## Lint, type-check, and test

clean: ## Remove caches and generated artifacts (keeps .venv and .env)
	rm -rf .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage coverage.xml
	rm -rf artifacts/logs artifacts/coverage.xml
	find . -type d -name __pycache__ -not -path './.venv/*' -prune -exec rm -rf {} +
