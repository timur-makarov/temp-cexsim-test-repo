# Universal Agentic Makefile Interface for Market Monorepo
.PHONY: help setup dev run test test-backend test-contracts test-e2e test-unit lint fmt build-all build-frontend build-contracts docker-build docker-up docker-down

help: ## Show this help message
	@echo "Universal Agentic Engineering Commands:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

setup: ## Initialize dependencies and prepare local environment
	@if [ ! -f .env ] && [ -f .env.example ]; then cp .env.example .env && echo "✅ Initialized .env from .env.example"; fi
	@echo "✅ Dependencies and environment ready."

launchpad-dev: ## Run local Polygon Launchpad dev node (RPC, Bundler, Paymaster)
	@npx -y @polygon-labs/launchpad dev

launchpad-setup: ## Check and install Launchpad dependencies
	@npx -y @polygon-labs/launchpad --help >/dev/null 2>&1 && echo "✅ Polygon Launchpad CLI ready." || echo "⚠️ Polygon Launchpad CLI will download via npx."

deploy-contracts: ## Deploy smart contracts to running Polygon node
	@./scripts/deploy.sh

dev: ## Run local development backend server
	@cargo run --bin market

run: dev ## Alias for dev

test: test-backend ## Run all test suites

test-backend: ## Run backend unit and integration tests
	@cargo test --workspace -- --nocapture

test-e2e: ## Run outer-boundary black-box E2E tests
	@cargo test --test '*' -- --nocapture

test-unit: ## Run unit tests
	@cargo test --lib -- --nocapture

test-contracts: ## Run Foundry contract tests
	cd contracts && forge test

lint: ## Run code linter and typecheckers
	@cargo clippy --workspace --all-targets -- -D warnings

fmt: ## Format code
	@cargo fmt --all

build-frontend: ## Build frontend assets
	@cd frontend && npm run build

build-contracts: ## Build smart contracts with Foundry
	cd contracts && forge build

build-all: build-contracts build-frontend ## Build contracts and frontend
	@cargo build --workspace

docker-build: ## Build docker images
	@docker compose build

docker-up: ## Start full stack with web and background market maker bots
	@docker compose up -d

docker-down: ## Stop docker containers
	@docker compose down
