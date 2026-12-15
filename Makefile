.PHONY: help install test lint format package serve tf-validate tf-lint security check

help:           ## Show targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

install:        ## Create the virtualenv with dev dependencies
	uv sync

test:           ## Unit tests (set TEST_DATABASE_URL to include the database integration tests)
	uv run pytest

lint:           ## Lint and format-check Python
	uv run ruff check .
	uv run ruff format --check .

format:         ## Auto-format Python and Terraform
	uv run ruff format .
	uv run ruff check --fix .
	terraform fmt -recursive infra

package:        ## Build dist/lambda.zip (Linux arm64 wheels, from any OS)
	./scripts/build_lambda.sh

serve:          ## Run locally against DATABASE_URL, no key needed: http://localhost:8000/graphql
	AUTH_DISABLED=1 uv run uvicorn headline_api.app:app --reload

tf-validate:    ## Validate both Terraform stacks
	cd infra/bootstrap && terraform init -backend=false -input=false >/dev/null && terraform validate
	cd infra/envs/prod && terraform init -backend=false -input=false >/dev/null && terraform validate

tf-lint:        ## tflint all Terraform
	cd infra && tflint --init --config "$$PWD/.tflint.hcl" && tflint --recursive --config "$$PWD/.tflint.hcl"

security:       ## Checkov policy-as-code scan
	uvx --python 3.12 checkov -d infra --config-file infra/.checkov.yaml

check: lint test package tf-validate tf-lint security  ## Everything CI runs
