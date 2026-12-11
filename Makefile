.PHONY: help install dev serve test lint fmt migrate docker clean

help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Install dependencies
	pip install -r requirements.txt

dev: ## Run with auto-reload
	python run.py --reload

serve: ## Run production server
	python run.py

test: ## Run the test suite
	python -m pytest tests -q

lint: ## Static analysis
	python -m pyflakes app/ run.py

migrate: ## Apply schema upgrades without starting the server
	python scripts/migrate.py

docker: ## Build the container image
	docker build -t truckauto:latest .

clean: ## Remove caches and local database
	find . -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .ruff_cache
