import { describe, expect, it } from 'vitest'

import {
  JOB_FAILURE,
  jobFailure,
  charsLabel,
  chunksLabel,
  citedPageLabel,
  collidingNames,
  documentName,
  documentNames,
  documentOption,
  elideShared,
  documentsDative,
  documentsLabel,
  fileLabel,
  fileName,
  formatBytes,
  formatDate,
  formatDuration,
  formatMoment,
  formatTime,
  formatWhen,
  jobGoalLabel,
  jobNameLabel,
  jobResultLabel,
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

describe('charsLabel', () => {
  it('counts characters in words, with the number grouped', () => {
    expect(charsLabel(1)).toMatch(/^1 знак$/)
    expect(charsLabel(2)).toMatch(/^2 знака$/)
    expect(charsLabel(11)).toMatch(/^11 знаков$/)
    expect(charsLabel(24182)).toMatch(/^24\s182 знака$/)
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

describe('collidingNames', () => {
  it('names only the documents whose name is not unique', () => {
    expect([...collidingNames(['ПРИКАЗЫВАЮ:', 'Акт', 'ПРИКАЗЫВАЮ:'])]).toEqual(['ПРИКАЗЫВАЮ:'])
  })

  it('is empty when every name is its own', () => {
    expect(collidingNames(['Акт', 'Счёт']).size).toBe(0)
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

describe('jobFailure', () => {
  it('says whether retrying can help, when the pipeline names the kind', () => {
    expect(
      jobFailure('TransientError: OCR server unreachable: All connection attempts failed'),
    ).toBe('Сервис распознавания не ответил. Повторите позже.')
    expect(jobFailure('PermanentError: upload is larger than 67108864 bytes')).toBe(
      'Этот файл не удалось обработать — повтор не поможет.',
    )
  })

  it('falls back to the neutral sentence rather than print an exception', () => {
    expect(jobFailure(undefined)).toBe(JOB_FAILURE)
    expect(jobFailure('')).toBe(JOB_FAILURE)
    expect(jobFailure('ValueError: bad chunk')).toBe(JOB_FAILURE)
    expect(jobFailure('PermanentError: bad chunk')).not.toMatch(/PermanentError/)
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
    expect(jobGoalLabel({ kind: 'upload', targets: ['scan.pdf'] })).toBe('scan.pdf')
    expect(jobGoalLabel({ kind: 'upload', targets: [] })).toBe('Загрузка документа')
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

  it('shows a connector entry by its name, not by its address', () => {
    expect(
      jobGoalLabel({ kind: 'sources', targets: ['ecology__mnr-gov-ru__1-26-63c1f480.pdf'] }),
    ).toBe('Источник: 1-26.pdf')
  })

  it('names a re-read by the document a person knows, never by its hash', () => {
    expect(jobGoalLabel({ kind: 'reread', targets: ['Дивидендная политика'] })).toBe(
      'Распознать заново: Дивидендная политика',
    )
  })

  it('says a re-read is a re-read even when the name did not survive', () => {
    expect(jobGoalLabel({ kind: 'reread', targets: [] })).toBe('Распознать заново документ')
  })
})

describe('jobNameLabel', () => {
  it('drops the prefix a list row does not need', () => {
    expect(jobNameLabel({ kind: 'upload', targets: ['scan.pdf'] })).toBe('scan.pdf')
    expect(jobNameLabel({ kind: 'sources', targets: ['docs/a.pdf'] })).toBe('a.pdf')
  })

  it('still says what happened when the name is not one file', () => {
    expect(jobNameLabel({ kind: 'sources', targets: ['a.pdf', 'b.pdf'] })).toBe('2 файла')
    expect(jobNameLabel({ kind: 'sources', targets: [] })).toBe('Все файлы из папки')
    expect(jobNameLabel({ kind: 'paths', targets: [] })).toBe('Файлы на устройстве')
    expect(jobNameLabel({ kind: 'upload', targets: [] })).toBe('Документ с устройства')
    expect(jobNameLabel({ kind: 'corpus', targets: [] })).toBe('Все документы')
  })

  it('leaves a re-read row with just the name, because the row says the rest', () => {
    expect(jobNameLabel({ kind: 'reread', targets: ['Дивидендная политика'] })).toBe(
      'Дивидендная политика',
    )
    expect(jobNameLabel({ kind: 'reread', targets: [] })).toBe('Документ')
  })
})

describe('jobResultLabel', () => {
  it('says what a finished job left in the index', () => {
    expect(jobResultLabel({ documents: [{ pages: 14, chunks: 3 }] })).toBe(
      'стр. 1–14 · 3 фрагмента',
    )
    expect(jobResultLabel({ documents: [{ pages: 1, chunks: 1 }] })).toBe('стр. 1 · 1 фрагмент')
  })

  it('counts documents when the job produced more than one', () => {
    expect(
      jobResultLabel({
        documents: [
          { pages: 2, chunks: 4 },
          { pages: 3, chunks: 6 },
        ],
      }),
    ).toBe('2 документа · 10 фрагментов')
  })

  it('says nothing rather than nothing-in-particular', () => {
    expect(jobResultLabel({ documents: [] })).toBe('')
  })
})

describe('formatDuration', () => {
  it('answers how long instead of making the reader subtract', () => {
    expect(formatDuration('2026-11-02T10:19:00Z', '2026-11-02T10:20:00Z')).toBe('1 мин')
    expect(formatDuration('2026-11-02T10:19:04Z', '2026-11-02T10:19:56Z')).toBe('52 с')
    expect(formatDuration('2026-11-02T10:19:00Z', '2026-11-02T11:31:30Z')).toBe('1 ч 12 мин')
    expect(formatDuration('2026-11-02T10:19:30Z', '2026-11-02T12:20:00Z')).toBe('2 ч')
  })

  it('says nothing when an end is missing or impossible', () => {
    expect(formatDuration('2026-11-02T10:19:00Z', null)).toBe('')
    expect(formatDuration(null, '2026-11-02T10:20:00Z')).toBe('')
    expect(formatDuration('2026-11-02T10:20:00Z', '2026-11-02T10:19:00Z')).toBe('')
  })
})

describe('formatMoment', () => {
  it('repeats the date only when the job crossed midnight', () => {
    // Local wall-clock dates: the same-day check is about the reader's day, not UTC.
    const lateEvening = new Date(2026, 10, 2, 23, 58).toISOString()
    const afterMidnight = new Date(2026, 10, 3, 0, 4).toISOString()
    expect(formatMoment(lateEvening, new Date(2026, 10, 2, 23, 59).toISOString())).toMatch(
      /^\d{1,2}:\d{2}$/,
    )
    expect(formatMoment(lateEvening, afterMidnight)).toMatch(/^0?3\.11\.2026, \d{1,2}:\d{2}$/)
  })

  it('says nothing without an end', () => {
    expect(formatMoment('2026-11-02T10:19:00Z', null)).toBe('')
  })
})

describe('formatWhen', () => {
  const now = new Date('2026-11-02T12:00:00Z')

  it('places a row in time, not just on a clock', () => {
    expect(formatWhen('2026-11-02T07:19:00Z', now)).toMatch(/^сегодня, \d{1,2}:\d{2}$/)
    expect(formatWhen('2026-11-01T09:00:00Z', now)).toMatch(/^вчера, \d{1,2}:\d{2}$/)
  })

  it('names the day for anything older, and the year when it is another one', () => {
    expect(formatWhen('2026-06-14T09:00:00Z', now)).toMatch(/^14 июня, \d{1,2}:\d{2}$/)
    expect(formatWhen('2025-06-14T09:00:00Z', now)).toMatch(/^14 июня 2025 г\., \d{1,2}:\d{2}$/)
  })

  it('returns nothing for a value it cannot read', () => {
    expect(formatWhen('nope', now)).toBe('')
    expect(formatWhen(null, now)).toBe('')
  })
})

describe('fileLabel', () => {
  it('drops the connector prefix and our hash so the name alone tells documents apart', () => {
    expect(fileLabel('procurement__www-roseltorg-ru__oferta_ua_01122025-7066a881.pdf')).toBe(
      'oferta_ua_01122025.pdf',
    )
  })

  it('drops a second hash stacked on the first', () => {
    expect(fileLabel('sport__storage-minsport-gov-ru__Constitution_e408e9e9e2-7d71dc6d.pdf')).toBe(
      'Constitution.pdf',
    )
  })

  it('drops a hash made of digits only', () => {
    expect(
      fileLabel('procurement__www-roseltorg-ru__oferta_uslugi_eis_01122025-73918260.pdf'),
    ).toBe('oferta_uslugi_eis_01122025.pdf')
  })

  it('keeps a date that only looks like a hash', () => {
    expect(fileLabel('ecology__mnr-gov-ru__2026-04.pdf')).toBe('2026-04.pdf')
    expect(fileLabel('scans__local__акт-01122025.pdf')).toBe('акт-01122025.pdf')
  })

  it('keeps a name that has no hash at all', () => {
    expect(fileLabel('health__static-0-minzdrav-gov-ru__инструкция.pdf')).toBe('инструкция.pdf')
  })

  it('keeps an ordinary path as its file name', () => {
    expect(fileLabel('/tmp/scans/scan.pdf')).toBe('scan.pdf')
  })

  it('never returns nothing', () => {
    expect(fileLabel('')).toBe('')
  })
})

describe('documentOption', () => {
  it('names the row the way the rest of the app names the document', () => {
    const row = documentOption({ document_id: 'd1', title: 'Акт приёма', source: '/in/act.pdf' })
    expect(row).toEqual({ id: 'd1', name: 'Акт приёма', meta: 'act.pdf' })
  })

  it('shows the file name, never the folder the ingest read it from', () => {
    const row = documentOption({
      document_id: 'd2',
      source_name: 'uploads/inbox/hash__prikaz-41.pdf',
    })
    expect(row.name).toBe('prikaz-41.pdf')
    expect(row.meta).toBe('prikaz-41.pdf')
  })
})

describe('elideShared', () => {
  it('prints only the part twins do not share', () => {
    const shown = elideShared(['prikaz-41.pdf', 'prikaz-42.pdf'])
    expect(shown.get('prikaz-41.pdf')).toBe('…41.pdf')
    expect(shown.get('prikaz-42.pdf')).toBe('…42.pdf')
  })

  it('keeps the tail of the shared part, so the number still reads', () => {
    const shown = elideShared(['uploads/alpha__prikaz-41.pdf', 'uploads/alpha__prikaz-42.pdf'])
    expect(shown.get('uploads/alpha__prikaz-41.pdf')).toBe('…41.pdf')
  })

  it('leaves a name alone when it has no twin to share anything with', () => {
    expect(elideShared(['zakl.pdf']).get('zakl.pdf')).toBe('zakl.pdf')
  })

  it('leaves a pair alone when what they share is too short to be the problem', () => {
    const shown = elideShared(['a-1.pdf', 'a-2.pdf'])
    expect(shown.get('a-1.pdf')).toBe('a-1.pdf')
    expect(shown.get('a-2.pdf')).toBe('a-2.pdf')
  })

  it('does not invent a word out of the shared part', () => {
    // `gazprom-accounting-report-` ends at a separator: keeping its last four characters
    // printed `…ort-6mnth-2026.pdf`, a fragment of a word that the two names share.
    const shown = elideShared([
      'gazprom-accounting-report-6mnth-2026.pdf',
      'gazprom-accounting-report-3mnth-2026.pdf',
    ])
    expect(shown.get('gazprom-accounting-report-6mnth-2026.pdf')).toBe('…6mnth-2026.pdf')
  })

  it('never spends an ellipsis on a few characters, and never makes a name longer', () => {
    const pairs = [
      ['prikaz-41.pdf', 'prikaz-42.pdf'],
      ['gazprom-accounting-report-6mnth-2026.pdf', 'gazprom-accounting-report-3mnth-2026.pdf'],
      ['a-1.pdf', 'a-2.pdf'],
      ['report-3mnth.pdf', 'report-6mnth.pdf'],
      ['D0-9F-D0-BE-AAA.pdf', 'D0-9F-D0-BE-BBB.pdf'],
    ]
    for (const labels of pairs) {
      for (const [full, shown] of elideShared(labels)) {
        if (shown === full) continue
        expect(shown.startsWith('…')).toBe(true)
        expect(full.length - shown.length).toBeGreaterThanOrEqual(6)
      }
    }
  })

  it('never eats the characters that tell the two apart', () => {
    const shown = elideShared(['prikaz-41.pdf', 'prikaz-41a.pdf'])
    expect(new Set(shown.values()).size).toBe(2)
  })
})
