.PHONY: check deps lint arch fmt test typecheck docs-check docs-index test-all bench eval clean

# Every plugin is a workspace member: without --all-packages `uv run pytest` cannot
# import a plugin that the root project does not list as its own dependency.
deps:
	uv sync --all-packages --quiet

check: deps lint arch typecheck test docs-check
	@echo "check: ok"

lint:
	uv run ruff format --check .
	uv run ruff check .

arch:
	uv run lint-imports
	uv run python scripts/arch_check.py

fmt:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run --with pyright pyright packages/core/src packages/*/src

test:
	uv run pytest -q -m "not integration and not bench"

test-all:
	uv run pytest -q

docs-check:
	uv run python scripts/docs_check.py

docs-index:
	uv run python scripts/docs_check.py --write-index

bench:
	uv run pytest -q -m bench --benchmark-only || true

eval:
	@echo "eval: not wired yet (needs golden-set + models baseline, see docs/tasks/)"

clean:
	rm -rf .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -exec rm -rf {} +
