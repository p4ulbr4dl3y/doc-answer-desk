# ADR-0047: хранилища - порты, размер файла - фитнес-функция

- Статус: accepted
- Дата: 2026-11-04
- Касается: `services`, `packages/lib-storage`, `packages/lib-layout`, `packages/session-jsonl`, `scripts/size_check.py`
- Дополняет: ADR-0033 (production ingest), ADR-0018 (HTTP adapter)

## Контекст

`PipelineService.__init__` сам создавал `BlobStore`, `PageCache` и `LayoutStore` -
файловые адаптеры, зашитые в use-case слой. Для single-node это работает, но замена
FS на S3 или БД означала бы правку services, а не нового адаптера. `SessionLog` был
жёстко привязан к JSONL, хотя сессии - такая же инфраструктура.

Параллельно четыре класса выросли в монолиты: `Pipeline` (1248 строк, 42 метода),
`PipelineService` (1833/42), `PgVectorStore` (1264/40), `app.py` (1551 строка, 42
маршрута). Проблема не в длине строк, а в том, что у класса несколько причин
изменения: HTTP-ресурс, схема БД, сценарий использования и оркестрация лежали в одном
месте.

## Решение

1. **Протоколы хранения - в libs, реализации - рядом.**
   - `packages/lib-storage`: `BlobStorage`, `PageCache` + файловые адаптеры.
   - `packages/lib-layout`: `LayoutStore` + файловая реализация.
   - `packages/session-jsonl`: `SessionStore` + JSONL-реализация.
   `PipelineService` и `ChatService` принимают зависимости конструктором; `open()` -
   удобная фабрика с файловыми дефолтами. В тестах - in-memory реализации. `KeyStore`
   остаётся в `apps/api`: auth - граница приложения (ADR-0021).
2. **Классы дробятся по причинам изменения, а не по строкам.**
   - `Pipeline` - фасад; построение, ингест, retrieval, ответ и каталог - отдельные
     модули, публичный API сохраняется.
   - `PipelineService` - фасад; `use_cases/{ingest,documents,pages,retrieval,ask}.py`
     держат сценарии, `views.py`/`page_views.py` - DTO, `policy.py` - общие границы.
     Use cases импортируют фасад только под `TYPE_CHECKING` (ARCH036).
   - `apps/api/app.py` - `routes/{documents,sources,sessions,ask,search,jobs,keys,health}.py`.
   - `PgVectorStore` - `schema.py`, `mapping.py`, `documents.py`, `lexical.py`, фасад.
3. **`scripts/size_check.py` держит baseline.** Новый файл > 500 строк или рост
   существующего сверх baseline - красный CI. Это фитнес-функция: она не запрещает
   большие файлы навсегда, а требует осознанного решения и записи в baseline.
4. **Coverage-% не вводится.** Конвенция уже выбрала conformance и критические ветки;
   процент строк мотивирует тесты ради тестов.

## Альтернативы

- **Оставить файловые адаптеры в services.** Дешевле сейчас, дороже при первом же
  переезде; и тесты продолжают писать в `/tmp`.
- **Дробить по 100 строк.** Механическое дробление рвёт связность и не уменьшает
  причины изменения.
- **Coverage gate вместо size gate.** Не отвечает на вопрос «сколько причин изменения
  у файла».

## Последствия

- `services` зависит от протоколов, а не от `pathlib`; файловые дефолты остаются в
  `open()`.
- Baseline `size_check.py` обновляется в PR, где файл осознанно вырос; молчаливый рост
  невозможен.
- Публичные импорты `Pipeline`, `PipelineService`, `PgVectorStore` не меняются -
  внутренняя раскладка не ломает тесты и адаптеры.
- `policy.py` разрывает цикл `service -> use_cases -> service`: общие лимиты больше не
  требуют импортировать фасад в рантайме, а ARCH036 не даёт вернуть этот цикл.
