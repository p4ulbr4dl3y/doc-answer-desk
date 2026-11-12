import { Button } from '@/components/ui'

import type { PageEditing } from './ReadingList'

/** An entry of the document's actions menu, as the menu takes it. */
export type DocumentAction = {
  label: string
  onSelect: () => void
  danger?: boolean
  disabled?: boolean
}

/**
 * What a page being edited can be asked to do, in the two places that ask it.
 *
 * The strip and the actions menu offered the same three acts — return the machine's layout,
 * read the page again, save — and each had grown its own copy of the wording, the guard and
 * the disabled state. Both read this: one vocabulary, so «Вернуть разметку» cannot mean one
 * thing on the strip and another in the menu.
 */
export function editingActions(editing: PageEditing | undefined) {
  const isEditing = Boolean(editing && editing.editing !== null)
  const hasRevision = Boolean(
    isEditing && (editing!.correctionsByPage.get(editing!.editing!)?.revision ?? 0) > 0,
  )
  const onRestore = () => void editing?.onRestore(editing.editing!)?.()
  const onReread = async () => {
    await editing?.onReread(editing.editing!)()
    editing?.onCancel()
  }

  const restoreOrReread = hasRevision ? (
    <Button
      variant="ghost"
      size="sm"
      onClick={onRestore}
      disabled={editing?.restoring}
      title="Вернуть машинную разметку страницы"
      className="text-caption text-ink-soft"
    >
      Вернуть разметку
    </Button>
  ) : editing && !editing.isDirty ? (
    <Button
      variant="ghost"
      size="sm"
      onClick={onReread}
      disabled={editing.rereading}
      title={editing.rereadTitle ?? 'Распознать эту страницу заново с помощью OCR'}
      className="text-caption text-ink-soft"
    >
      {editing.rereading ? 'Читаю…' : (editing.rereadLabel ?? 'Распознать заново')}
    </Button>
  ) : null

  const cancel = editing ? (
    <Button
      variant="ghost"
      size="sm"
      onClick={editing.onCancel}
      disabled={editing.saving}
      title={editing.isDirty ? 'Отменить несохранённые изменения' : 'Закрыть режим правки'}
      data-layout-cancel
    >
      {editing.isDirty ? 'Отменить' : 'Закрыть'}
    </Button>
  ) : null

  const save = editing ? (
    <Button
      size="sm"
      onClick={editing.onSaveCurrent}
      disabled={!editing.isDirty || editing.saving}
      title="Сохранить страницу (⌘Enter)"
      data-layout-save
    >
      {editing.saving ? 'Сохраняю…' : 'Сохранить'}
    </Button>
  ) : null

  // The menu says the same thing without the strip; a page with no revision and no edit to
  // lose is the one case that gets no entry at all.
  const menu: DocumentAction[] = !isEditing
    ? []
    : hasRevision
      ? [{ label: 'Вернуть машинную разметку страницы', onSelect: onRestore }]
      : editing && !editing.isDirty
        ? [
            {
              label: `${editing.rereadLabel ?? 'Распознать заново'}: эта страница`,
              onSelect: onReread,
            },
          ]
        : []

  return { isEditing, hasRevision, restoreOrReread, cancel, save, menu, onRestore, onReread }
}
