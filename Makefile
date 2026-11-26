.PHONY: check deps demo lint doctor coverage test-parallel arch arch-scope size size-baseline design fmt test e2e typecheck docs-check docs-index test-all bench test-integration eval eval-baseline clean ui-deps ui-types ui-check ui-e2e ui-screens web-size web-size-baseline web-boundary

# ARCH013 checks staged files plus everything committed since BASE. CI passes the PR base.
BASE ?= main

UI := apps/web

# Every plugin is a workspace member: without --all-packages `uv run pytest` cannot
# import a plugin that the root project does not list as its own dependency.
deps:
	uv sync --all-packages --quiet

demo: deps
	bash labs/hackathon-ii-kuznitsa/demo.sh

doctor:
	uv run python scripts/doctor.py

coverage: deps
	uv run pytest -q -m "not integration and not bench and not e2e" --cov=packages --cov=services --cov=apps --cov-report=term-missing --cov-report=html:.coverage-html

test-parallel: deps
	uv run pytest -q -m "not integration and not bench and not e2e" -n auto

check: deps lint arch arch-scope size typecheck test docs-check
	@echo "check: ok"

lint:
	uv run ruff format --check .
	uv run ruff check .

arch:
	uv run python scripts/arch_check.py

# The interface has laws too (docs/DESIGN.md): square corners, tokens, one closed type scale.
design:
	uv run python scripts/design_check.py

arch-scope:
	uv run python scripts/arch_check.py --scope $(if $(BASE),--base $(BASE),)

size:
	uv run python scripts/size_check.py

size-baseline:
	uv run python scripts/size_check.py --write

fmt:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run --with pyright pyright -p packages/core
	uv run --with pyright pyright

test:
	uv run pytest -q -m "not integration and not bench and not e2e"

e2e: deps
	uv run pytest -q -m e2e

test-integration: deps
	@export OCRAG_DB_ADMIN_DSN="$${OCRAG_DB_ADMIN_DSN:-postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag}"; \
	  export OCRAG_ADMIN_PASSWORD="$${OCRAG_ADMIN_PASSWORD:-test-admin-password-2026}"; \
	  export OCRAG_STORE_PASSWORD="$${OCRAG_STORE_PASSWORD:-test-store-password-2026}"; \
	  export OCRAG_STATE_PASSWORD="$${OCRAG_STATE_PASSWORD:-test-state-password-2026}"; \
	  export OCRAG_KEYS_PASSWORD="$${OCRAG_KEYS_PASSWORD:-test-keys-password-2026}"; \
	  export OCRAG_AUDIT_PASSWORD="$${OCRAG_AUDIT_PASSWORD:-test-audit-password-2026}"; \
	  export OCRAG_BLOBS_PG_DSN="$${OCRAG_BLOBS_PG_DSN:-postgresql://ocrrag_state:$${OCRAG_STATE_PASSWORD}@127.0.0.1:55432/ocrrag}"; \
	  export OCRAG_PGVECTOR_DSN="$${OCRAG_PGVECTOR_DSN:-postgresql://ocrrag_store:$${OCRAG_STORE_PASSWORD}@127.0.0.1:55432/ocrrag}"; \
	  export OCRAG_STORE_DSN="$$OCRAG_PGVECTOR_DSN"; \
	  export OCRAG_SESSION_PG_DSN="$${OCRAG_SESSION_PG_DSN:-postgresql://ocrrag_state:$${OCRAG_STATE_PASSWORD}@127.0.0.1:55432/ocrrag}"; \
	  export OCRAG_TENANCY_PG_DSN="$${OCRAG_TENANCY_PG_DSN:-postgresql://ocrrag_store:$${OCRAG_STORE_PASSWORD}@127.0.0.1:55432/ocrrag}"; \
	  export OCRAG_SESSION_PG_DSN="$${OCRAG_SESSION_PG_DSN:-postgresql://ocrrag_state:$${OCRAG_STATE_PASSWORD}@127.0.0.1:55432/ocrrag}"; \
	  export OCRAG_TENANCY_PG_DSN="$${OCRAG_TENANCY_PG_DSN:-postgresql://ocrrag_store:$${OCRAG_STORE_PASSWORD}@127.0.0.1:55432/ocrrag}"; \
	  uv run python scripts/db_bootstrap.py; \
	  uv run pytest -q -m integration

test-all:
	uv run pytest -q

docs-check:
	uv run python scripts/docs_check.py

docs-index:
	uv run python scripts/docs_check.py --write-index

# The web client is a Node project, not part of `make check`: Python-only CI stays
# Node-free, and the `web` job runs this target next to the Python matrix (ADR-0030).
ui-deps:
	cd $(UI) && npm ci --no-audit --no-fund

# Two generated files, one of them not from the schema: `schema.d.ts` says what a field is,
# `lib/wire.ts` says which tokens a free `string` field may hold and where a number stops
# (ADR-0077). Both drift silently without a gate, so both are written by this target.
ui-types: deps
	uv run python scripts/export_openapi.py > $(UI)/openapi.json
	cd $(UI) && npm run api:types
	uv run python scripts/export_wire_vocab.py

ui-check: ui-deps ui-types design web-size web-boundary
	@git diff --exit-code -- $(UI)/src/api/schema.d.ts $(UI)/src/lib/wire.ts || \
		(echo "ui-check: the generated api files are stale, run make ui-types"; exit 1)
	cd $(UI) && npm run format
	cd $(UI) && npm run lint
	cd $(UI) && npm run typecheck
	cd $(UI) && npm test
	cd $(UI) && npm run build
	@echo "ui-check: ok"

# Semantic boundary has no baseline: legacy exceptions name their ADR on the source line.
web-boundary:
	uv run python scripts/web_boundary_check.py
	uv run pytest -q tests/test_web_boundary_check.py

# The web equivalent of `make size` (ADR-0060): a screen or a data module that keeps
# several reasons to change may not grow, and no new one may appear.
web-size:
	uv run python scripts/web_size_check.py

web-size-baseline:
	uv run python scripts/web_size_check.py --write

# Browser smoke: the built SPA with intercepted API responses. No backend, no OCR fixtures.
# `--project chromium` is the flows only: the picture stand keeps no committed baselines, so
# its missing snapshots would fail every run here instead of saying something about a screen.
ui-e2e: ui-deps ui-types
	cd $(UI) && npx playwright test --project chromium
	@echo "ui-e2e: ok"

# Full-stack smoke (not a gate): real bundle against a live API. Start the stack first
# (`make api` or `uv run ocrrag-api ...` plus `npm run preview`), then:
#   OCRAG_FULLSTACK=1 make ui-e2e-fullstack
ui-e2e-fullstack: ui-deps
	cd $(UI) && OCRAG_FULLSTACK=1 npx playwright test --config playwright.fullstack.config.ts
	@echo "ui-e2e-fullstack: ok"

# The picture stand (ADR-0068): every screen in `e2e/screens/scenes.json`, across four
# widths and both themes, photographed against the shared fixtures. The run is not a gate —
# a pixel diff belongs to a person, not to a threshold — so it is a separate target, and
# what it leaves behind is one lossless WebP contact sheet a reviewer can open at once.
ui-screens: ui-deps ui-types
	cd $(UI) && npx playwright test --project screens --update-snapshots
	@node $(UI)/e2e/screens/collect.mjs
	@node $(UI)/e2e/screens/contact-sheet.mjs
	@echo "ui-screens: ok -> $(UI)/screens/contact-sheet.webp"

bench:
	@if uv run pytest --collect-only -q -m bench >/dev/null 2>&1; then \
		uv run pytest -q -m bench; \
	else \
		echo "bench: no bench tests; manual measurements live in docs/bench"; \
	fi

# Supply-chain mirror (sec5, ADR-0074 §7.7): the `security` CI workflow is the gate.
# Locally the pip scanners always run; semgrep/trivy/gitleaks run only if installed.
security: deps
	uv run --with pip-audit pip-audit --strict
	# waiver: sec5-supply-chain (2026-11-12, до 2027-02-12): --skip B324, см. таску.
	uv run --with bandit bandit -r apps packages services -q --skip B324
	cd $(UI) && npm run audit
	@command -v semgrep >/dev/null && semgrep scan --config=p/python --config=p/security-audit --config=p/owasp-top-ten --error . || echo "security: semgrep not installed, CI covers it"
	@command -v trivy >/dev/null && trivy fs --severity HIGH,CRITICAL --exit-code 1 . || echo "security: trivy not installed, CI covers it"
	@command -v gitleaks >/dev/null && gitleaks detect --no-git --source . || echo "security: gitleaks not installed, CI covers it"

# CI eval: replay OCR + the real layout chunker + deterministic stand-ins. No model, no DB.
# The gate compares against the committed snapshot and fails on a drop beyond 2 pp.
EVAL_SPEC := configs/experiments/smoke.yaml
EVAL_CORPUS := packages/eval/tests/data
EVAL_BASELINE := $(EVAL_CORPUS)/eval-baseline.json

eval: deps
	mkdir -p .eval
	uv run python -m ocrrag_eval run --spec $(EVAL_SPEC) --corpus $(EVAL_CORPUS) \
		--smoke --spans-per-document 10 --out .eval/current.json
	uv run python -m ocrrag_eval gate --baseline $(EVAL_BASELINE) --current .eval/current.json

# Regenerate the baseline after an intended change to questions or metrics, never to hide a drop.
eval-baseline: deps
	uv run python -m ocrrag_eval run --spec $(EVAL_SPEC) --corpus $(EVAL_CORPUS) \
		--smoke --spans-per-document 10 --out $(EVAL_BASELINE)

clean:
	rm -rf .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -exec rm -rf {} +
