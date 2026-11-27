---
id: s1-agent-provider-plumbing
owner: session-1
scope:
  - packages/plugin-answerer-agent/**
  - docs/tasks/s1-agent-provider-plumbing.md
depends_on: [s1-agent-loop-hardening]
status: done
dod:
  - headers-setting
  - base-url-v1
  - error-url
  - tests
  - make-check-green
---

# s1-agent-provider-plumbing: подключение к реальному OpenAI-совместимому провайдеру

## Цель
Сделать живой прогон агента рутиной: провайдер, которому нужны свои заголовки
(сессия, идентификация клиента) и который отдаёт `base_url` с `/v1`, настраивается
через `AgentSettings`, без патча `plugin._client` в скрипте.

## Контекст
Живой прогон на OpenCode Go (`deepseek-v4.1-flash`) вскрыл две дыры:
- `CHAT_PATH` жёстко `/v1/chat/completions`, поэтому `base_url` приходилось задавать
  без `/v1` - вопреки конвенции OpenAI, где `/v1` уже часть base;
- заголовки не настраивались: `User-Agent` и `x-opencode-session` пришлось вписывать
  в приватный клиент после `setup()`.

Плюс текст `chat HTTP 404` не содержал URL, из-за чего 404 искали руками.

## Решение
- `AgentSettings.headers: dict[str, str]`: дополнительные заголовки запроса. Базовые
  `Content-Type` и `Authorization` (из `api_key`) собираются как раньше, затем
  перекрываются явными `headers` - конфиг сильнее дефолта.
- Путь чата выводится из `base_url`: если path заканчивается на `/v1`, используется
  `/chat/completions`, иначе `/v1/chat/completions`. Так работают и llama.cpp
  (`http://127.0.0.1:8091`), и OpenAI-совместимые шлюзы (`.../v1`), и OpenCode Go
  (`https://opencode.ai/inference/go/openai`).
- Ошибки HTTP несут URL запроса: `chat HTTP <status> at <url>: <snippet>`.
- Валидатор настроек запрещает `\r`/`\n` в именах и значениях заголовков: заголовок
  не должен уметь разваливать запрос на две строки.

## Не входит
- секреты в `headers` (для ключа есть `api_key`);
- стриминг, reasoning-параметры, второй провайдер;
- изменения ядра и контрактов.

## DoD
- `headers` из настроек попадают в каждый запрос; явный `Authorization` перекрывает `api_key`.
- `base_url` с `/v1` и без даёт один и тот же путь `/v1/chat/completions` (без `v1/v1`).
- Текст HTTP-ошибки содержит URL.
- Заголовок с переводом строки отвергается на этапе настроек.
- `make check` зелёный.
