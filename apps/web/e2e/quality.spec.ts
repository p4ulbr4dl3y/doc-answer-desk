import { expect, test } from './test'

import { routeApi } from './fixtures/api'
import { QUALITY_TICKETS } from './fixtures/corpus'

test('employee sees clarify chips, escalation ticket and letter disclosure in chat', async ({
  page,
}) => {
  const started = '2026-11-26T09:00:00Z'
  await routeApi(page, { me: { kind: 'token', scopes: ['ask', 'search', 'sessions:read'] } })
  await page.route('**/v1/sessions/sess-qual**', (route) =>
    route.fulfill({
      json: {
        session: {
          session_id: 'sess-qual',
          title: 'Согласование SLA',
          namespace: 'default',
          pipeline_hash: 'hash',
          model: '',
          started_at: started,
        },
        messages: [
          {
            seq: 1,
            role: 'user',
            text: 'Кто согласует нестандартный SLA?',
            ts: started,
            citations: [],
            body: [],
            steps: [],
            grounding: 'answerer',
            truncated: false,
          },
          {
            seq: 2,
            question_seq: 1,
            role: 'assistant',
            text: 'Уточните, для какого подразделения согласуется SLA?',
            ts: started,
            citations: [],
            body: [{ kind: 'text', number: 0, text: 'Уточните подразделение?' }],
            steps: [],
            grounding: 'answerer',
            truncated: false,
            decision: 'clarify',
            clarify_options: ['Дирекция ИБ', 'Техническая дирекция'],
          },
          {
            seq: 3,
            role: 'user',
            text: 'Для облачных провайдеров',
            ts: started,
            citations: [],
            body: [],
            steps: [],
            grounding: 'answerer',
            truncated: false,
          },
          {
            seq: 4,
            question_seq: 3,
            role: 'assistant',
            text: 'В действующих регламентах срок для облачных провайдеров не указан.',
            ts: started,
            citations: [],
            body: [],
            steps: [],
            grounding: 'answerer',
            truncated: false,
            refused: true,
            decision: 'escalate',
            ticket_id: QUALITY_TICKETS[0].id,
            ticket_number: QUALITY_TICKETS[0].number,
            ticket_email_to: QUALITY_TICKETS[0].email_to,
            ticket_email_subject: QUALITY_TICKETS[0].email_subject,
          },
        ],
        next_before: null,
        questions_before: 0,
      },
    }),
  )

  await page.goto('/chat/sess-qual')

  await expect(page.getByRole('heading', { name: 'Передано в Службу качества' })).toBeVisible()
  await expect(page.getByText('№СК-0004')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Спросить глубже' })).toHaveCount(0)

  await page.getByRole('button', { name: /Письмо в Службу качества/ }).click()
  await expect(page.getByText(/Тема: Срок согласования нестандартного SLA/)).toBeVisible()
})

test('quality specialist filters queue, publishes a ruling and downloads SFT export', async ({
  page,
}) => {
  let tickets = structuredClone(QUALITY_TICKETS)
  await routeApi(page, {
    me: {
      kind: 'token',
      scopes: ['ask', 'search', 'sessions:read', 'feedback:read', 'ingest'],
    },
  })

  await page.route(/\/v1\/quality-tickets(?:\?.*)?$/, (route) => {
    const status = new URL(route.request().url()).searchParams.get('status')
    return route.fulfill({
      json: {
        items: tickets.filter((ticket) => !status || ticket.status === status),
        open_count: tickets.filter((ticket) => ticket.status === 'open').length,
        resolved_count: tickets.filter((ticket) => ticket.status === 'resolved').length,
      },
    })
  })

  await page.route('**/v1/quality-tickets/*/resolve', async (route) => {
    const body = route.request().postDataJSON() as {
      specialist_answer: string
      regulation_document_id?: string
      regulation_title?: string
      section_ref?: string
    }
    const resolved = {
      ...tickets[0],
      status: 'resolved' as const,
      specialist_answer: body.specialist_answer,
      regulation_document_id: body.regulation_document_id ?? '',
      regulation_title: body.regulation_title ?? '',
      section_ref: body.section_ref ?? '',
      ruling_document_id: 'doc-ruling-0004',
      resolved_by: 'token:quality',
      resolved_at: '2026-11-26T12:00:00Z',
    }
    tickets = [resolved, tickets[1]]
    return route.fulfill({ json: resolved })
  })

  await page.goto('/quality')
  await expect(page.getByRole('heading', { name: 'Служба качества' })).toBeVisible()
  await expect(page.getByText('№СК-0004').first()).toBeVisible()

  await page.getByPlaceholder('Раздел 7, п. 7.4').fill('Раздел 7, п. 7.4')
  await page
    .getByPlaceholder(/Правило, по которому нужно отвечать/)
    .fill('Срок согласования нестандартного SLA составляет три рабочих дня.')
  await page.getByRole('button', { name: 'Опубликовать в базе знаний' }).click()

  await page.getByRole('button', { name: /В базе знаний/ }).click()
  await expect(
    page.getByText('Срок согласования нестандартного SLA составляет три рабочих дня.'),
  ).toBeVisible()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Скачать SFT JSONL' }).click()
  expect((await download).suggestedFilename()).toBe('quality-service-sft.jsonl')
})
