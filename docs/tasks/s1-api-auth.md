---
id: s1-api-auth
owner: session-1
scope:
  - apps/api/**
  - apps/cli/**
  - services/**
  - packages/session-jsonl/**
  - docs/tasks/s1-api-auth.md
  - docs/adr/0018-http-api.md
  - docs/adr/0021-auth-boundary.md
  - docs/ARCHITECTURE.md
depends_on: [s1-apps-api, s1-cli-services-e2e]
status: review
dod:
  - bearer-auth
  - fail-closed-bind
  - principal-in-services
  - session-owner
  - auth-tests
  - make-check-green
---

# s1-api-auth: аутентификация и авторизация на границе приложения

## Цель
Дать API сетевой вход с аутентификацией, не протаскивая identity в ядро и не заводя
порт-пустышку. Решение и границы - ADR-0021.

## Границы
- `apps/api/` получает `auth.py`: `AuthSettings` из env, `Authenticator` (`Protocol`),
  `LocalAuthenticator`, `BearerAuthenticator`; глобальный `before_request`-хук и
  инъекция principal в хендлеры.
- `services/` получает `Principal`, `LOCAL_PRINCIPAL`, `Unauthenticated`, `Forbidden`;
  `principal` - первый позиционный аргумент use case'ов; scope-проверки и владелец
  сессии живут здесь.
- `packages/session-jsonl/` получает `attrs` в `SessionLog.start`; схема события не
  меняется, старые журналы читаются.
- `apps/cli/` передаёт `LOCAL_PRINCIPAL`: локальный процесс - доверенная граница.
- JWT/OIDC, rate limiting, мультитенантность и изоляция корпусов не входят.

## Решения
- **authn в адаптере, authz в use case.** Токены и секреты не покидают `apps/api`;
  правила «кому что можно» не могут быть обойдены вторым приложением.
- **Fail-closed.** `off` разрешён только на loopback; неизвестный режим, пустой файл
  токенов и внешний bind - `ConfigError` до сборки пайплайна.
- **Забыть нельзя.** Хук закрывает все роуты, кроме трёх публичных; `principal`
  обязателен в сигнатурах сервисов.
- **Чужая сессия - 404.** Владелец пишется в `attrs["subject"]`; журнал без владельца
  видит только локальный principal.
- **Плагинов нет.** `ocrrag.auth` entry point не заводится: auth не стадия, а граница.

## DoD
| DoD | Где |
|---|---|
| `bearer-auth` | `apps/api/src/ocrrag_api/auth.py`: режимы, дайджесты, `hmac.compare_digest` |
| `fail-closed-bind` | `AuthSettings.check_bind`, `__main__` передаёт реальный host |
| `principal-in-services` | `services/src/ocrrag_services/principal.py`, сигнатуры use case'ов |
| `session-owner` | `SessionLog.start(attrs=...)`, `ChatService._check_owner`, фильтр `list_sessions` |
| `auth-tests` | `apps/api/tests/test_auth.py`, `services/tests/test_sessions.py`, `packages/session-jsonl/tests` |
| `make-check-green` | `make check` |
