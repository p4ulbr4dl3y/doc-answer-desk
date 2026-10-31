---
id: s1-ui-trust
owner: session-1
scope:
  - apps/web/src/lib/answer.ts
  - apps/web/src/lib/answer.test.ts
  - apps/web/src/lib/document.ts
  - apps/web/src/lib/document.test.ts
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/api/schema.d.ts
  - apps/web/src/components/Answer.tsx
  - apps/web/src/components/CitationDialog.tsx
  - apps/web/src/components/Chat.tsx
  - apps/web/src/components/DocumentView.tsx
  - apps/web/src/components/ui.tsx
  - apps/web/src/routes/CorpusScreen.tsx
  - apps/web/src/routes/DocumentScreen.tsx
  - apps/web/src/routes/NewChatScreen.tsx
  - apps/web/src/routes/QueueScreen.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/test_api.py
  - services/src/ocrrag_services/__init__.py
  - services/src/ocrrag_services/service.py
  - services/tests/test_service.py
  - docs/API.md
  - docs/tasks/README.md
  - docs/tasks/s1-ui-trust.md
depends_on: [s1-ui-noise]
status: doing
dod:
  - stale-citations-marked
  - snippet-cleaned
  - truncation-marker
  - corpus-duplicates-distinguished
  - corpus-server-search
  - corpus-pagination
  - all-sessions
  - jobs-pagination
  - scan-action-named
  - document-heading-deduped
  - document-delete-secondary
  - document-error-friendly
  - desktop-ingest-compact
  - russian-file-picker
  - errors-without-internals
  - docs
  - make-check-green
  - ui-check-green
---

# s1-ui-trust: доверие к источникам и крайние случаи

## Цель
Довести рабочие экраны до состояния, в котором пользователь понимает, откуда взят
ответ, видит весь корпус и всю историю, а ошибка не выглядит технической.

## Границы
- `apps/web/src/lib/answer.ts`, `answer.test.ts`: чистить OCR-сниппет от HTML-мусора,
  повторяющихся строк и служебных скобок; узнавать `[обрезано]` наравне с `(обрезано)`.
- `apps/web/src/api/queries.ts`, `client.ts`: ссылки на документы цитат, полная история
  диалогов, серверный поиск и сортировка корпуса.
- `apps/web/src/components/Answer.tsx`, `Chat.tsx`, `CitationDialog.tsx`,
  `SessionScreen.tsx`: недоступный документ называется честно, не предлагает переход и
  не оставляет ложное «Документ».
- `apps/web/src/routes/CorpusScreen.tsx`: серверный поиск, честная пагинация, имя файла
  рядом с одинаковыми названиями.
- `apps/web/src/routes/NewChatScreen.tsx`: «Показать ещё» для всей истории диалогов.
- `apps/web/src/routes/QueueScreen.tsx`: понятное имя сверки, история заданий порциями,
  двухколоночная раскладка на десктопе, русский выбор файла.
- `apps/web/src/routes/DocumentScreen.tsx`, `DocumentView.tsx`, `lib/document.ts`:
  не дублировать заголовок, убрать удаление из основного ряда, объяснить большую ошибку.
- `apps/web/src/components/ui.tsx`: ошибка без `request: <id>` и имён полей; тихая
  красная кнопка для удаления.
- `apps/api/src/ocrrag_api/app.py`, `services/src/ocrrag_services/service.py`,
  `apps/api/tests/test_api.py`, `services/tests/test_service.py`: `GET /documents`
  получает `q` и `sort`; старые вызовы без них работают как раньше.
- `docs/API.md`: контракт `GET /documents`.
- Документация: этот таск.

## Решения
- **Цитата помнит только id, но не имя.** `GET /documents/{id}/pages` уже отдаёт
  `title`, `source_name`, `page_count`; клиент добирает имя для тех цитат, которых нет в
  загруженной странице корпуса. Пустой `pages` - документ удалён или переиндексирован, и
  экран говорит это, а не «Документ» и не предлагает открыть.
- **Сниппет - это OCR, а не HTML.** Теги таблиц, `\(`/`\)`, строки из одной пунктуации и
  подряд идущие одинаковые строки убираются; слова не выдумываются и не переводятся.
- **Поиск по корпусу - серверный.** Клиентский поиск по первым страницам молча терял
  документы; `q` и `sort` применяются до курсора, поэтому `total`, страницы и поиск
  говорят об одном и том же множестве.
- **История не обрезается молча.** Диалоги листаются курсором, задания показываются
  порциями с явным «Показать ещё»; лимит сервера (`MAX_JOBS = 100`) остаётся фактом
  контракта, а не невидимым обрывом списка.
- **Опасное действие не стоит рядом с просмотром.** Удаление документа уходит вниз
  страницы и требует второго нажатия.
- **Ошибка - для читателя.** Идентификатор запроса и имена полей остаются в логах и
  ответе API, но не в интерфейсе.

## DoD
- Цитата на отсутствующий документ помечена «документ больше не в корпусе», переход к
  документу не предлагается; существующий документ называется своим именем.
- `cleanSnippet` убирает `<table>`, `\(`, `\)`, строки без букв и повтор подряд;
  `[обрезано]` распознаётся и не печатается.
- Два документа с одинаковым названием различаются именем файла в строке корпуса.
- Поиск и сортировка корпуса идут по всему корпусу; «Показать ещё» догружает следующую
  страницу, счётчик показывает найденное, а не загруженное.
- В чате доступна вся история диалогов, а не 10 последних; история заданий листается.
- Кнопка сверки называется понятно без `title`; на 1280 px индексация занимает две
  колонки.
- На странице документа заголовок не повторяется, удаление - отдельное тихое действие,
  ошибка большого документа объяснена без «API».
- Выбор файла - русский, выбранный файл виден по имени и размеру.
- Ошибки не показывают `request:` и имена полей.
- `make check` и `make ui-check` зелёные; live-проверка 390×844 без горизонтальной
  прокрутки.
