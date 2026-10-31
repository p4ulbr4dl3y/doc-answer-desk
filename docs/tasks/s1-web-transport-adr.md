---
id: s1-web-transport-adr
owner: session-1
scope:
  - docs/adr/0034-web-transport.md
  - docs/adr/0035-contract-versions.md
  - docs/tasks/s1-web-transport-adr.md
  - docs/tasks/README.md
depends_on: []
status: planned
dod:
  - adr-web-transport
  - adr-contract-versions
  - docs-check-green
---

# s1-web-transport-adr: как браузер получает защищённые байты и потоки

## Зачем

Два блокера фаз 2 и 3 стоят не кода, а решения:

1. **Картинки страниц.** Браузер ходит в API с `Authorization` (`apps/web/src/api/client.ts`,
   `BearerAuthenticator` в `apps/api/src/ocrrag_api/auth.py`). `<img src="/documents/…/image">`
   этот заголовок поставить не может и получит `401`. Та же проблема у скачивания `/raw`.
2. **Отмена и потоки.** `EventSource` тоже не умеет заголовки, а `/ask` на 45 секунд
   (`plugin-answerer-agent/settings.py:64`) нельзя оставлять работающим после закрытия вкладки.

Плюс назрел спор о версиях: `PROTOCOL_MAJOR` бампается в каждом PR «на всякий случай», хотя
аддитивное поле с дефолтом ничего не ломает.

## Границы

- Входит: два ADR и строки в `docs/contracts/ports@1.md`, если формулировка политики их требует.
- Не входит: код, роуты, правки `client.ts`.

## Решения

- **ADR-0034 «Браузер и защищённые байты/потоки».** Изображения и `/raw` забираются `fetch` с
  токеном и живут как `blob:` URL в кэше react-query; `<img src>` на защищённый роут запрещён.
  SSE читается `fetch` + `ReadableStream`, не `EventSource`. Отмена - контракт, а не удобство:
  `AbortController` на клиенте, `request.is_disconnected` на сервере, без отмены поток не мержится.
- **Границы `/raw`.** Только sniffed `application/pdf`, `image/png`, `image/jpeg`, `nosniff`,
  `Content-Disposition: inline`, scope `search`. Всё остальное - `415`, а не «попробуем отдать».
- **ADR-0035 «Версии контракта».** Новое поле с дефолтом в модели данных - без бампа; новый метод
  или параметр протокола - бамп порта (`ProtocolMismatch` до `setup()`); conformance обязан
  доказывать новое поле, иначе оно не существует.

## DoD

| DoD | Где |
|---|---|
| `adr-web-transport` | `docs/adr/0034-web-transport.md`: fetch+blob, fetch-стрим, отмена, границы `/raw` |
| `adr-contract-versions` | `docs/adr/0035-contract-versions.md`: правила бампа и роль conformance |
| `docs-check-green` | `make docs-check`, `make arch` |
