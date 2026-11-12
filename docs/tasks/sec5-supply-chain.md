---
id: sec5-supply-chain
owner: arena
scope:
  - .github/workflows/ci.yml
  - .github/workflows/security.yml
  - .github/workflows/release.yml
  - .github/dependabot.yml
  - packages/core/src/ocrrag_core/registry.py
  - packages/core/tests/
  - pyproject.toml
  - apps/web/package.json
  - docker-compose.yml
  - compose.multi.yaml
  - Dockerfile
  - apps/web/Dockerfile
  - Makefile
  - docs/CONVENTIONS.md
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/tasks/sec5-supply-chain.md
  - docs/tasks/README.md
depends_on: [sec0-hardening-zeros]
status: done
dod:
  - ci-security-job-gate
  - dependabot-configured
  - sbom-and-signed-release
  - plugin-allowlist-enforced
  - image-hygiene-readonly-rootfs
  - negative-test-23
---

# sec5-supply-chain: security-джоба CI, Dependabot, SBOM, allowlist плагинов

## Зачем

F-16 и F-17: в CI нет ни одной security-проверки (джобы `check`, `integration`, `web`),
образы закреплены тегами, а `ghcr.io/ggml-org/llama-server:latest` меняется под деплоем без
участия репозитория; реестр плагинов грузит любой установленный entry point, то есть
выполняет произвольный код любого пакета в окружении.

Решение: `docs/adr/0074-security-hardening.md` §7.

## Границы

- Входит: workflow `security` (`pip-audit`, `npm audit --omit=dev`, `bandit`, `semgrep`
  с наборами python/security-audit/owasp-top-ten, `trivy fs`, `trivy image`, `gitleaks`) с
  гейтом на critical/high и waiver только через запись в этой таске; `dependabot.yml`
  (pip/uv, npm, docker, actions, еженедельно, группировка минорных); SBOM (CycloneDX) и
  подпись образа в релизном workflow; allowlist плагинов в `registry.py` (неизвестное имя
  в спеке → `ConfigError`); гигиена образа и `read_only` rootfs в compose.
- Не входит: digest-пины (сделаны в `sec0-hardening-zeros`), песочница контейнеров
  (`sec4-untrusted-input`).

## Решения по ходу

- Сканеры — в отдельном workflow, а не в `check`: локальный `make check` не обязан ставить
  trivy и semgrep, гейт PR при этом остаётся.
- Waiver оформляется записью с датой и сроком, а не игнором в конфиге сканера:
  подавленное предупреждение без срока становится постоянным.
- Allowlist плагинов не запрещает новые плагины — он требует назвать плагин в спеке, что и
  так происходит: меняется только поведение при опечатке и при «установилось само».
- `uv.lock` и `package-lock.json` остаются единственной правдой (`--frozen`, `npm ci`);
  обновление lock — отдельный коммит `chore(deps)` по `docs/CONVENTIONS.md` §1.
- Сканеры ставятся в CI через `uv run --with`/`uvx` и версии actions: `pyproject.toml`
  и lock не тронуты (регенерация lock — только S1 по `docs/CONVENTIONS.md` §1),
  `apps/web/package.json` получил только скрипт `audit` (зависимостей не меняет).
- `user:` явный у всех сервисов compose: `api` → `ocrrag`, `db` → `postgres`;
  `web`/`edge`/модели остались `root` (bind :80/:443 у края; у моделей нет
  непривилегированного пользователя в образе) — компенсировано `read_only` rootfs.
- Проводка allowlist в startup (`services/.../service.py`, eval runner:
  `load(allow=spec_names)` + `require_spec` до `Pipeline.build`) — за владельцами
  сервисов, вне scope; механизм и тест здесь.

## Waiver-ы (F-16)

- B324 (2026-11-12, срок до 2027-02-12): `hashlib.sha1` в
  `packages/plugin-chunker-layout/src/ocrrag_plugin_chunker_layout/_text.py:207`
  (`_chunk_id` — контент-хэш чанка, первые 16 hex-цифр; не граница безопасности,
  не подпись, не токен). Подавление: `--skip B324` в `security.yml` и `make security`
  с пометкой `# waiver: sec5-supply-chain`. Фикс (`usedforsecurity=False`) —
  за владельцем плагина, код плагина вне scope. Gate остаётся: любая новая HIGH падает.
- Проверено локально на ветке: `pip-audit --strict` — чисто (exit 0; workspace-пакеты
  не на PyPI — ожидаемо, не находка); `npm audit --omit=dev --audit-level=high` —
  0 vulnerabilities; `bandit` — 1 HIGH (выше, waiver) + MEDIUM ниже гейта
  (B608 SQL-строки в параметризованных запросах, B104/B108 в тестах, B615 в плагине).
  `semgrep`/`trivy`/`gitleaks` локально не ставились — их гейт только в CI.

## DoD

- Workflow `security` зелёный на текущем дереве либо все waiver записаны в таске.
- Тест 23 из плана (неизвестный плагин → `ConfigError`); conformance реестра не сломан.
- Релизный артефакт содержит SBOM; статусы F-16, F-17 обновлены в `docs/SECURITY.md`.
- Ветка `feat/sec5-supply-chain` смержена в main. DoD закрыт полностью.
