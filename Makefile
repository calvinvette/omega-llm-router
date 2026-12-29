.DEFAULT_GOAL := help
CONFIG_SCRIPT ?= ./scripts/config-manager
UV ?= uv
PY := .venv/bin/python
RUN := python3 -B scripts/containers.py
SRC := router scripts
.PHONY: help configure-init configure-setup configure-setup-ci configure-status configure-edit configure-update
.PHONY: install dev test test-cov lint lint-fix format type-check quality clean
.PHONY: docker-build docker-run docker-tag docker-push docker-build-push smoke deploy-image deploy

help: ## List commands without requiring installed dependencies
	@awk 'BEGIN {FS = ":.*## "; print "Usage: make <target>"} /^[a-zA-Z0-9_.-]+:.*## / {printf "  %-24s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

configure-init: ## Create local defaults and preserve existing values
	@$(CONFIG_SCRIPT) init
configure-setup: ## Prompt for configuration
	@$(CONFIG_SCRIPT) init --interactive
configure-setup-ci: configure-init configure-status ## Initialize and validate local defaults
configure-status: ## Check the local settings
	@$(CONFIG_SCRIPT) status
configure-edit: ## Open local settings with EDITOR
	@$(CONFIG_SCRIPT) edit
configure-update: ## Change one setting with KEY and VALUE
	@$(CONFIG_SCRIPT) update -k "$$KEY" -v "$${VALUE?Supply VALUE}"

install: ## Install the locked Python development tools
	@command -v $(UV) >/dev/null || { echo 'Install uv to manage .venv'; exit 1; }
	$(UV) sync --locked
dev: install ## Validate the sample policy for local development
	$(PY) -m router check --policy config/policy.example.json
test: ## Run isolated tests
	$(PY) -B -m unittest discover -s tests -v
test-cov: ## Collect Python test coverage
	$(PY) -m coverage run --source=router,scripts -m unittest discover -s tests
	$(PY) -m coverage report -m
lint: ## Check Python style and shell syntax without writing
	.venv/bin/ruff format --check $(SRC) tests
	.venv/bin/ruff check $(SRC) tests
	sh -n scripts/config-manager
lint-fix: ## Apply safe Ruff fixes
	.venv/bin/ruff check --fix $(SRC) tests
format: ## Format Python sources
	.venv/bin/ruff format $(SRC) tests
type-check: ## Run mypy
	.venv/bin/mypy $(SRC)
quality: lint type-check test ## Run all fast checks after make install
clean: ## Remove local test and type checker caches
	@python3 -c 'import shutil, pathlib; [shutil.rmtree(p) for p in map(pathlib.Path, [".mypy_cache", ".ruff_cache"]) if p.is_dir() and not p.is_symlink()]; pathlib.Path(".coverage").unlink(missing_ok=True)'

docker-build: ## Build a local image with ENGINE
	$(RUN) build
docker-run: ## Serve the configured policy in the foreground
	$(RUN) run
smoke: ## Verify the local image without external networking
	$(RUN) smoke
docker-tag: ## Tag the image as REMOTE_IMAGE
	$(RUN) tag
docker-push: ## Push an explicitly tagged REMOTE_IMAGE
	$(RUN) push
docker-build-push: docker-build ## Build, tag and publish explicitly
	$(MAKE) docker-tag
	$(MAKE) docker-push
deploy-image: docker-build-push ## Publish the chosen image for deployment
deploy: ## Run a supplied executable deployment script
	@test -n "$$DEPLOY_SCRIPT" && test -x "$$DEPLOY_SCRIPT" || { echo "Set DEPLOY_SCRIPT to a reviewed executable"; exit 1; }
	@"$$DEPLOY_SCRIPT"
