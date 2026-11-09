import { describe, expect, it } from 'vitest'

import { MAX_UPLOAD_BYTES, addUploads, isAllowedUpload, uploadDraft } from './upload'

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
    expect(drafts.map((draft) => draft.file.name)).toEqual(['one.pdf', 'two.png', 'notes.txt'])
    expect(rejected).toEqual(['archive.zip'])
  })

  it('does not queue the same file twice', () => {
    const first = addUploads([], [file('one.pdf')])
    const second = addUploads(first.drafts, [file('one.pdf')])
    expect(second.drafts).toHaveLength(1)
  })

  it('rejects a file larger than the server accepts', () => {
    const huge = file('huge.pdf', 'application/pdf', 1)
    Object.defineProperty(huge, 'size', { value: MAX_UPLOAD_BYTES + 1 })
    expect(addUploads([], [huge]).rejected).toEqual(['huge.pdf'])
  })
})
