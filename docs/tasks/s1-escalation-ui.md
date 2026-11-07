---
id: s1-escalation-ui
owner: session-1
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/tests/
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/service.py
  - apps/api/tests/
  - apps/web/src/api/
  - apps/web/src/components/
  - apps/web/src/lib/
  - apps/web/src/routes/
  - docs/API.md
  - docs/design/escalation-prototype.html
  - docs/tasks/s1-escalation-ui.md
depends_on: [s1-answerer-escalation, s1-api-sse]
status: doing
dod:
  - escalate-step
  - deep-name-on-info
  - refusal-is-a-state
  - door-in-answer
  - phase-split
  - deep-knob
  - stalled-turn
  - unit-core
  - unit-web
  - design-gate
---

# s1-escalation-ui: глубокий поиск в интерфейсе

## Зачем

Бэкенд умеет второй проход после отказа (`s1-answerer-escalation`), но UI о нём не знает:
`AskStreamBody` не отправляет `escalation`, `StepKind` не принимает `escalate`, `Answer`
не читает `answer.escalation`, в настройках нет ручки. Читатель получает отказ и не может
ничего сделать — при том что ручка `escalation=auto` в API уже есть.

Отдельная дырка: `/info` не сообщает, есть ли в пайплайне второй ответчик. Ручка без этого
факта либо врёт (обещает проход, которого нет), либо объясняет, почему она мертва — оба
запрещены (`DESIGN.md §11.6`).

## Что меняется

1. `PipelineDescription.escalation` — имя глубокого ответчика или `""`; `PipelineInfo`
   в `/info` публикует его. Клиент узнаёт возможность до вопроса.
2. Прогресс отдаёт шаг `escalate` (в ядре он уже есть): клиент режет ход на два прохода
   по этому шагу, а не склеивает два ответа в один текст.
3. Транспорт: `AskStreamBody.escalation` (`off` | `auto`, по умолчанию `off`); `StepKind`
   расширяется `escalate`; `useLiveAsk` на передаче хода чистит превью и держит отказ
   первым проходом (`firstRefusal`), иначе отказ и глубокий ответ склеиваются в абзац.
4. `LiveSteps`: заголовок второй фазы («Глубокий поиск · N фрагментов · время») и
   состояние «Модель не отвечает» с «Повторить» рядом — молчание дольше 30 с это состояние,
   а не тишина.
5. `Answer`: отказ — состояние «Ответа нет» с дверью «Спросить глубже» в самом отказе;
   после прохода — метка «Глубокий поиск · N с» и свёрнутый первый отказ. Дверь рисуется
   только там, где второй ответчик есть.

## DoD

- `StepKind`/`STEP_KINDS`/`AskStreamBody`/`ChatSearch` знают глубокий поиск; поисковый
  параметр `escalation=auto` переживает перезагрузку (`lib/search.ts`).
- Ход с `escalate` не печатает отказ и ответ одним текстом (тест `useLiveAsk`).
- Отказ без второго ответчика — без двери; со вторым — дверь, которая переспрашивает
  тот же вопрос с `escalation=auto`.
- Неудачный второй проход: «Второй проход не дошёл до конца.» + «Повторить», без стека.
- `make check`, `make design`, `make ui-check` зелёные.
