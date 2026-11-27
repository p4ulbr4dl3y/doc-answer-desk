import { describe, expect, it } from 'vitest'

import { formatBytes } from './format'
import {
  MAX_UPLOAD_BYTES,
  UPLOAD_ACCEPT,
  addSources,
  addUploads,
  draftName,
  fileDrafts,
  isAllowedUpload,
  refusalNote,
  sourceDrafts,
  sourceTitles,
  uploadDraft,
  uploadFormats,
} from './upload'

function file(name: string, type = 'application/pdf', size = 10): File {
  return new File([new Uint8Array(size)], name, { type, lastModified: 1 })
}

describe('isAllowedUpload', () => {
  it('accepts what the server can OCR', () => {
    expect(isAllowedUpload(file('a.pdf'))).toBe(true)
    expect(isAllowedUpload(file('b.png', 'image/png'))).toBe(true)
    expect(isAllowedUpload(file('c.jpg', 'image/jpeg'))).toBe(true)
    expect(isAllowedUpload(file('d.webp', 'image/webp'))).toBe(true)
    expect(isAllowedUpload(file('e.tiff', 'image/tiff'))).toBe(true)
    expect(isAllowedUpload(file('f.bmp', 'image/bmp'))).toBe(true)
    expect(
      isAllowedUpload(
        file('g.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
      ),
    ).toBe(true)
    expect(
      isAllowedUpload(
        file('h.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
      ),
    ).toBe(true)
    expect(isAllowedUpload(file('i.csv', 'text/csv'))).toBe(true)
    expect(isAllowedUpload(file('j.md', 'text/markdown'))).toBe(true)
    expect(isAllowedUpload(file('notes.txt', 'text/plain'))).toBe(true)
  })

  it('rejects anything else before it is sent', () => {
    expect(isAllowedUpload(file('archive.zip', 'application/zip'))).toBe(false)
    expect(isAllowedUpload(file('song.mp3', 'audio/mp3'))).toBe(false)
  })
})

describe('uploadDraft', () => {
  it('starts unnamed and undecided', () => {
    const draft = uploadDraft(file('scan.pdf'))
    expect(draft.title).toBe('')
    expect(draft.error).toBeNull()
  })
})

describe('addUploads', () => {
  it('queues every accepted file and names the rest', () => {
    const { drafts, rejected } = addUploads(
      [],
      [
        file('one.pdf'),
        file('two.png', 'image/png'),
        file('notes.txt', 'text/plain'),
        file('archive.zip', 'application/zip'),
      ],
    )
    expect(fileDrafts(drafts).map((draft) => draft.file.name)).toEqual([
      'one.pdf',
      'two.png',
      'notes.txt',
    ])
    expect(rejected).toEqual([{ name: 'archive.zip', why: 'format' }])
  })

  it('does not queue the same file twice', () => {
    const first = addUploads([], [file('one.pdf')])
    const second = addUploads(first.drafts, [file('one.pdf')])
    expect(second.drafts).toHaveLength(1)
  })

  it('rejects a file larger than the server accepts', () => {
    const huge = file('huge.pdf', 'application/pdf', 1)
    Object.defineProperty(huge, 'size', { value: MAX_UPLOAD_BYTES + 1 })
    expect(addUploads([], [huge]).rejected).toEqual([{ name: 'huge.pdf', why: 'size' }])
  })
})

describe('addSources', () => {
  const rows = [
    { uri: 'contracts/act.pdf', label: 'act.pdf' },
    { uri: 'scans/act.pdf', label: 'act.pdf' },
  ]

  it('queues folder files beside files from the computer', () => {
    const mixed = addSources(addUploads([], [file('one.pdf')]).drafts, rows)

    expect(mixed.map((draft) => draft.kind)).toEqual(['file', 'source', 'source'])
    expect(mixed.map(draftName)).toEqual(['one.pdf', 'act.pdf', 'act.pdf'])
    expect(sourceDrafts(mixed).map((draft) => draft.uri)).toEqual([
      'contracts/act.pdf',
      'scans/act.pdf',
    ])
  })

  it('keeps the row, and the name typed into it, when a file is picked again', () => {
    const named = addSources([], rows).map((draft) =>
      draft.kind === 'source' && draft.uri === 'scans/act.pdf'
        ? { ...draft, title: 'Акт сверки' }
        : draft,
    )

    const again = addSources(named, [...rows, { uri: 'scans/b.pdf', label: 'b.pdf' }])

    expect(again).toHaveLength(3)
    expect(again[1]?.title).toBe('Акт сверки')
  })
})

describe('sourceTitles', () => {
  it('sends only the names that were typed, by address', () => {
    const [first, second, third] = sourceDrafts(
      addSources(
        [],
        [
          { uri: 'a.pdf', label: 'a.pdf' },
          { uri: 'b.pdf', label: 'b.pdf' },
          { uri: 'c.pdf', label: 'c.pdf' },
        ],
      ),
    )

    expect(
      sourceTitles([{ ...first!, title: '  Акт сверки ' }, { ...second!, title: '   ' }, third!]),
    ).toEqual({ 'a.pdf': 'Акт сверки' })
  })
})

describe('formats, in words', () => {
  it('lets a file through on its suffix when the browser mislabels it', () => {
    // Windows: a `.csv` is "an Excel sheet", a `.md` has no type at all.
    expect(isAllowedUpload(file('table.csv', 'application/vnd.ms-excel'))).toBe(true)
    expect(isAllowedUpload(file('NOTES.MD', ''))).toBe(true)
    expect(isAllowedUpload(file('archive.zip', ''))).toBe(false)
    expect(isAllowedUpload(file('no-suffix', ''))).toBe(false)
  })

  it('names every kind the server takes, and images once', () => {
    expect(uploadFormats()).toBe(
      'PDF, изображения, Word, Excel, PowerPoint, CSV, Markdown, HTML и текст',
    )
  })

  it('offers the picker every type and every suffix', () => {
    expect(UPLOAD_ACCEPT.split(',')).toEqual(
      expect.arrayContaining(['application/pdf', '.pdf', '.docx', '.md', '.markdown', '.htm']),
    )
  })

  it('says why each file was not taken, one sentence per reason', () => {
    expect(
      refusalNote([
        { name: 'a.heic', why: 'format' },
        { name: 'huge.pdf', why: 'size' },
        { name: 'b.rtf', why: 'format' },
      ]),
    ).toBe(
      `Формат не подходит: a.heic, b.rtf. Подойдут ${uploadFormats()}. Больше ${formatBytes(MAX_UPLOAD_BYTES)}: huge.pdf.`,
    )
    expect(refusalNote([])).toBeNull()
  })
})
