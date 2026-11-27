import { describe, expect, it } from 'vitest'

import type { DocumentInfo, SessionInfo } from '@/api/types'
import {
  PALETTE_GROUPS,
  actionItems,
  documentItems,
  groupItems,
  paletteItems,
  paletteRows,
  rankItems,
  sessionItems,
} from './palette'
import type { PaletteItem } from './palette'

function document(id: string, title: string, sourceName = ''): DocumentInfo {
  return {
    document_id: id,
    // What the server would answer (`ocrrag_core.titles`): the title, else the heading,
    // else the file. The client prints it; it does not re-derive it.
    display_name: title || sourceName,
    title,
    source: sourceName ? `upload:${sourceName}` : '',
    source_name: sourceName,
    chunks: 1,
    page_from: 0,
    page_to: 0,
    content_hash: '',
    title_source: 'ocr',
    heading: '',
    origin: 'upload',
    attrs: {},
  } as DocumentInfo
}

function session(id: string, title: string): SessionInfo {
  return {
    session_id: id,
    title,
    started_at: '2026-11-01T08:00:00Z',
    model: 'fake',
    namespace: 'default',
    pipeline_hash: 'hash',
  } as SessionInfo
}

describe('action items', () => {
  it('lists the three screens and a new dialogue, in reach order', () => {
    const places = actionItems().flatMap((item) => ('to' in item.target ? [item.target.to] : []))
    expect(places).toEqual(['/', '/queue', '/search', '/corpus'])
    expect(actionItems().every((item) => item.kind === 'action')).toBe(true)
  })

  it('carries the three themes for the keyboard, after the places', () => {
    const themes = actionItems().flatMap((item) =>
      'run' in item.target ? [item.target.value] : [],
    )
    expect(themes).toEqual(['light', 'dark', 'system'])
    expect(
      actionItems()
        .slice(-3)
        .map((item) => item.title),
    ).toEqual(['Тема: светлая', 'Тема: тёмная', 'Тема: как в системе'])
  })

  it('opens on the places and holds the theme back until it is asked for', () => {
    // The palette is a way to go somewhere; three theme rows at the top of an untouched
    // list made it open on a preference. They stay reachable — ADR-0039 — by their word.
    const items = paletteItems({ documents: [document('doc-1', 'Договор')], sessions: [] })
    expect(paletteRows('', items).map((item) => item.title)).toEqual([
      'Новый диалог',
      'Загрузить документы',
      'Поиск по тексту',
      'Все документы',
      'Договор',
    ])
    expect(paletteRows('тема', items).map((item) => item.title)).toEqual(
      expect.arrayContaining(['Тема: светлая', 'Тема: тёмная', 'Тема: как в системе']),
    )
  })
})

describe('document and session items', () => {
  it('names a document by its title, or by the file when the title is empty', () => {
    const items = documentItems([
      document('doc-1', 'Договор аренды', 'dogovor.pdf'),
      document('doc-2', '', 'scan.pdf'),
    ])
    expect(items.map((item) => item.title)).toEqual(['Договор аренды', 'scan.pdf'])
    expect(items[0]).toMatchObject({
      id: 'document:doc-1',
      kind: 'document',
      target: { to: '/corpus/$documentId', documentId: 'doc-1' },
    })
    expect(items[0]?.subtitle).toBe('dogovor.pdf')
    expect(items[1]?.subtitle).toBeUndefined()
  })

  it('prints the name the server decided, not one it assembles itself', () => {
    // One naming rule (`ocrrag_core.titles`), answered as `display_name`: a palette with its
    // own precedence is the fourth copy of a rule that already disagreed with itself twice.
    const [item] = documentItems([
      { ...document('doc-1', '', 'scan.pdf'), heading: 'Глава 2', display_name: 'Глава 2' },
    ])
    expect(item?.title).toBe('Глава 2')
    expect(item?.subtitle).toBe('scan.pdf')
  })

  it('keeps an untitled dialogue findable instead of showing an empty row', () => {
    const [item] = sessionItems([session('session-1', '')])
    expect(item?.title).toBe('Диалог без названия')
    expect(item?.target).toEqual({ to: '/chat/$sessionId', sessionId: 'session-1' })
  })

  it('finds a document by the file it prints under its name', () => {
    const documents = documentItems([document('doc-1', 'Договор аренды', 'dogovor-2026.pdf')])
    expect(rankItems('dogovor', documents).map((item) => item.id)).toEqual(['document:doc-1'])
  })

  it('ranks a name match above a file match', () => {
    const documents = documentItems([
      document('doc-1', 'Отчёт за год', 'dogovor.pdf'),
      document('doc-2', 'Dogovor аренды', 'scan.pdf'),
    ])
    expect(rankItems('dogovor', documents).map((item) => item.id)).toEqual([
      'document:doc-2',
      'document:doc-1',
    ])
  })

  it('puts actions before documents before dialogues', () => {
    const items = paletteItems({
      documents: [document('doc-1', 'Договор')],
      sessions: [session('session-1', 'Договор')],
    })
    expect(items.map((item) => item.kind)).toEqual([
      'action',
      'action',
      'action',
      'action',
      'action',
      'action',
      'action',
      'document',
      'session',
    ])
  })
})

describe('ranking', () => {
  const items: PaletteItem[] = [
    { id: 'a', kind: 'document', title: 'Договор аренды', target: { to: '/corpus' } },
    { id: 'b', kind: 'document', title: 'Субдоговор на год', target: { to: '/corpus' } },
    { id: 'c', kind: 'session', title: 'Вопрос про договор', target: { to: '/' } },
    { id: 'd', kind: 'document', title: 'Акт приёма', target: { to: '/corpus' } },
    { id: 'e', kind: 'document', title: 'Договор поставки', target: { to: '/corpus' } },
  ]

  it('prefers a prefix, then a word prefix, then a substring', () => {
    expect(rankItems('договор', items).map((item) => item.id)).toEqual(['a', 'e', 'c', 'b'])
  })

  it('keeps the input order when two items score the same', () => {
    expect(
      rankItems('договор', items)
        .slice(0, 2)
        .map((item) => item.id),
    ).toEqual(['a', 'e'])
  })

  it('matches a word in the middle without regard to case', () => {
    expect(rankItems('  ДОГОВОР ', items).map((item) => item.id)).toEqual(['a', 'e', 'c', 'b'])
  })

  it('drops items that do not match at all', () => {
    expect(rankItems('накладная', items)).toEqual([])
  })

  it('returns everything in order for an empty query', () => {
    expect(rankItems('   ', items).map((item) => item.id)).toEqual(['a', 'b', 'c', 'd', 'e'])
  })
})

describe('groups', () => {
  it('always shows actions, then documents, then dialogues', () => {
    const groups = groupItems([
      { id: 's', kind: 'session', title: 'Диалог', target: { to: '/' } },
      { id: 'd', kind: 'document', title: 'Документ', target: { to: '/corpus' } },
      { id: 'a', kind: 'action', title: 'Действие', target: { to: '/' } },
    ])
    expect(groups.map((group) => group.label)).toEqual([
      PALETTE_GROUPS.action,
      PALETTE_GROUPS.document,
      PALETTE_GROUPS.session,
    ])
    expect(groups.map((group) => group.items.map((item) => item.id))).toEqual([['a'], ['d'], ['s']])
  })

  it('hides an empty group instead of showing a heading with nothing under it', () => {
    const groups = groupItems([{ id: 'a', kind: 'action', title: 'Действие', target: { to: '/' } }])
    expect(groups.map((group) => group.kind)).toEqual(['action'])
  })
})
