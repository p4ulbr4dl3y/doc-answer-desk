---
id: kuz4-web-quality-desk
owner: arena
scope:
  - apps/web/**
  - docs/tasks/kuz4-web-quality-desk.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [kuz3-quality-loop]
status: review
dod:
  - clarify-option-chips-in-chat
  - escalation-ticket-block-and-email-disclosure
  - quality-service-desk-screen
  - initiator-sees-ticket-status-and-ruling
  - ui-check-green
---

# kuz4-web-quality-desk: веб-интерфейс уточняющих вариантов и кабинета Службы качества

Отображение кнопок быстрого уточнения при `clarify`, блока созданного запроса `№СК-…`
в чате сотрудника и панели «Служба качества» для привязки официального ответа к регламенту
и мгновенного пополнения базы знаний с соблюдением `docs/DESIGN.md`.

## Как это выглядит (после сверки с DESIGN.md)

- Уточнение — ряд чипов под подписью `.rule-label` «Уточните»; выбор отправляет тот же
  `ask`, что и композер, и ничего нового на провод не кладёт.
- Обращение — строка диалога, а не карточка: волосяная линия слева, номер один раз в моно,
  статус словами (`Ожидает ответа` / `В базе знаний`), письмо — раскрытие, разъяснение
  появляется у инициатора без права `feedback:read` (`GET /v1/quality-tickets/{id}`).
- Кабинет — `PageHeader`, ряд чипов-фильтров со счётчиками сервера, очередь рейлом и
  открытое обращение в мере; на телефоне — одна колонка в порядке работы.
- Форма публикации — `Select` без выбранного регламента (`placeholder`), поле раздела и
  поле разъяснения с границами из `lib/wire`; отказ сервера печатается `ErrorNotice`.
- SFT — кнопка, а не ссылка: байты идут с токеном, имя файла `quality-service-sft.jsonl`.
- Зеркало экрана в каталоге стенда: `e2e/screens/scenes.json` (`quality-*`), ответы — в
  `e2e/fixtures/api.ts`.
