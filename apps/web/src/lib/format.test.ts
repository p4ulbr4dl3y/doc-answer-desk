import { describe, expect, it } from 'vitest'

import {
  JOB_FAILURE,
  chunksLabel,
  citedPageLabel,
  documentName,
  documentNames,
  documentsDative,
  documentsLabel,
  fileName,
  formatBytes,
  formatDate,
  formatTime,
  jobGoalLabel,
  jobStageLabel,
  jobStateLabel,
  pageLabel,
  pagesLabel,
  plural,
  sourceLabel,
} from './format'

describe('pageLabel', () => {
  it('shows one-based pages', () => {
    expect(pageLabel(0, 0)).toBe('стр. 1')
  })

  it('shows a range for a chunk that spans pages', () => {
    expect(pageLabel(6, 7)).toBe('стр. 7–8')
  })
})

describe('citedPageLabel', () => {
  it('says nothing about a one-page document', () => {
    // "стр. 1" is the whole document, not a place in it.
    expect(citedPageLabel({ page_from: 0, page_to: 0 }, 1)).toBe('')
  })

  it('keeps the page when the document has more than one', () => {
    expect(citedPageLabel({ page_from: 0, page_to: 0 }, 12)).toBe('стр. 1')
  })

  it('keeps the page when the count is unknown', () => {
    expect(citedPageLabel({ page_from: 4, page_to: 4 }, undefined)).toBe('стр. 5')
  })

  it('always shows a range that spans pages', () => {
    expect(citedPageLabel({ page_from: 1, page_to: 2 }, 2)).toBe('стр. 2–3')
  })
})

describe('pagesLabel', () => {
  it('counts a single page in words', () => {
    expect(pagesLabel(2, 2)).toBe('3 страницы')
  })

  it('shows a range otherwise', () => {
    expect(pagesLabel(1, 3)).toBe('стр. 2–4')
  })
})

describe('plural', () => {
  it('picks the Russian form by the last digits', () => {
    expect(plural(1, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагмент')
    expect(plural(3, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагмента')
    expect(plural(11, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагментов')
    expect(plural(21, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагмент')
    expect(plural(112, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагментов')
  })
})

describe('chunksLabel', () => {
  it('counts chunks in words', () => {
    expect(chunksLabel(0)).toBe('0 фрагментов')
    expect(chunksLabel(5)).toBe('5 фрагментов')
    expect(chunksLabel(22)).toBe('22 фрагмента')
  })
})

describe('documentsLabel', () => {
  it('counts documents in words', () => {
    expect(documentsLabel(1)).toBe('1 документ')
    expect(documentsLabel(30)).toBe('30 документов')
  })
})

describe('documentsDative', () => {
  it('declines the noun after «по»', () => {
    expect(documentsDative(1)).toBe('1 документу')
    expect(documentsDative(3)).toBe('3 документам')
    expect(documentsDative(11)).toBe('11 документам')
    expect(documentsDative(21)).toBe('21 документу')
  })
})

describe('fileName', () => {
  it('takes the last path component', () => {
    expect(fileName('/data/acts/акт 1.pdf')).toBe('акт 1.pdf')
    expect(fileName('C:\\acts\\act.pdf')).toBe('act.pdf')
  })

  it('is empty when there is no name', () => {
    expect(fileName('')).toBe('')
  })
})

describe('documentName', () => {
  it('prefers the title the OCR found', () => {
    expect(
      documentName({
        document_id: 'x',
        title: 'Акт приёма-передачи',
        source_name: 'act.pdf',
        source: '/tmp/act.pdf',
      }),
    ).toBe('Акт приёма-передачи')
  })

  it('prefers the OCR heading over a random file name', () => {
    expect(
      documentName({
        document_id: 'x',
        heading: 'Договор купли-продажи №1',
        source_name: 'image1_kupi-prodai.jmvefv.png',
      }),
    ).toBe('Договор купли-продажи №1')
  })

  it('falls back to the recorded source name, never to a slug', () => {
    expect(
      documentName({ document_id: 'x', source_name: 'акт 1.pdf', source: '/data/акт 1.pdf' }),
    ).toBe('акт 1.pdf')
  })

  it('shows the file name when the source is all it has', () => {
    expect(documentName({ document_id: 'x', source: '/data/act.pdf' })).toBe('act.pdf')
  })

  it('is honest when nothing names the document', () => {
    expect(documentName({ document_id: '0123456789abcdef' })).toBe('Документ без названия')
  })
})

describe('documentNames', () => {
  it('indexes names by document id', () => {
    const names = documentNames([
      { document_id: 'a', title: 'Акт' },
      { document_id: 'b', source_name: 'policy.pdf' },
    ])
    expect(names.get('a')).toBe('Акт')
    expect(names.get('b')).toBe('policy.pdf')
  })
})

describe('formatDate', () => {
  it('passes an unparsable value through', () => {
    expect(formatDate('not-a-date')).toBe('not-a-date')
  })

  it('formats an ISO timestamp', () => {
    expect(formatDate('2026-10-31T12:00:00Z')).not.toBe('')
  })

  it('renders nothing for an empty value', () => {
    expect(formatDate(null)).toBe('')
    expect(formatDate(undefined)).toBe('')
  })
})

describe('formatTime', () => {
  it('renders a clock time', () => {
    expect(formatTime('2026-10-31T12:00:00Z')).toMatch(/\d{1,2}:\d{2}/)
  })

  it('renders nothing for a bad value', () => {
    expect(formatTime('nope')).toBe('')
  })
})

describe('jobStateLabel', () => {
  it('translates known states', () => {
    expect(jobStateLabel('queued')).toBe('в очереди')
    expect(jobStateLabel('running')).toBe('идёт')
    expect(jobStateLabel('done')).toBe('готово')
    expect(jobStateLabel('partial')).toBe('частично')
    expect(jobStateLabel('failed')).toBe('ошибка')
    expect(jobStateLabel('cancelled')).toBe('отменено')
  })

  it('passes an unknown state through', () => {
    expect(jobStateLabel('paused')).toBe('paused')
  })
})

describe('JOB_FAILURE', () => {
  it('offers an action instead of the plugin exception text', () => {
    expect(JOB_FAILURE).toBe('Не удалось обработать. Попробуйте ещё раз.')
    expect(JOB_FAILURE).not.toMatch(/[<>]|unlimited|OcrFailed|model output/)
  })
})

describe('sourceLabel', () => {
  it('prefers the stored title over the address', () => {
    expect(sourceLabel({ uri: 'docs/act-2024.pdf', title: 'Акт приёмки' })).toBe('Акт приёмки')
  })

  it('falls back to the file name, then the uri', () => {
    expect(sourceLabel({ uri: 'docs/act-2024.pdf' })).toBe('act-2024.pdf')
    expect(sourceLabel({ uri: '', title: '  ' })).toBe('')
  })
})

describe('formatBytes', () => {
  it('keeps an unknown size empty instead of zero bytes', () => {
    expect(formatBytes(0)).toBe('')
    expect(formatBytes(-1)).toBe('')
    expect(formatBytes(Number.NaN)).toBe('')
  })

  it('rounds into the largest unit that fits', () => {
    expect(formatBytes(512)).toBe('512 Б')
    expect(formatBytes(1536)).toBe('1,5 КБ')
    expect(formatBytes(64 * 1024 * 1024)).toBe('64 МБ')
  })
})

describe('jobStageLabel', () => {
  it('names the work without naming the machinery', () => {
    expect(jobStageLabel('ocr')).toBe('Распознавание текста')
    expect(jobStageLabel('chunking')).toBe('Разбиение на части')
    // Two pipeline steps, one thing the reader is waiting for.
    expect(jobStageLabel('contextualizer')).toBe('Подготовка к поиску')
    expect(jobStageLabel('embedding')).toBe('Подготовка к поиску')
    expect(jobStageLabel('indexing')).toBe('Сохранение')
  })

  it('says nothing when there is no stage to report', () => {
    expect(jobStageLabel('')).toBe('')
    expect(jobStageLabel(undefined)).toBe('')
  })

  it('does not leak a stage the screen does not know', () => {
    expect(jobStageLabel('transmogrify')).toBe('В работе')
  })
})

describe('jobGoalLabel', () => {
  it('names an upload by its file', () => {
    expect(jobGoalLabel({ kind: 'upload', targets: ['scan.pdf'] })).toBe('Загрузка: scan.pdf')
  })

  it('counts connector entries and files', () => {
    expect(jobGoalLabel({ kind: 'sources', targets: ['docs/a.pdf'] })).toBe('Источник: a.pdf')
    expect(jobGoalLabel({ kind: 'sources', targets: ['a.pdf', 'b.pdf', 'c.pdf'] })).toBe(
      'Источник: 3 файла',
    )
    expect(jobGoalLabel({ kind: 'paths', targets: ['/tmp/a.pdf'] })).toBe('Файлы: a.pdf')
  })

  it('names the corpus when no entry was chosen', () => {
    expect(jobGoalLabel({ kind: 'corpus', targets: [] })).toBe('Все документы')
  })
})
