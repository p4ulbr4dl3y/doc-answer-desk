import { describe, expect, it } from 'vitest'

import { MENU_GROUPS, groupItems, type GroupedItem, type MenuGroup } from './table-menu'

type Item = { label: string; group: MenuGroup }

describe('groupItems', () => {
  it('stands the groups in one order whatever order they arrive in', () => {
    const items: Item[] = [
      { label: 'Выбрать ячейку', group: 'read' },
      { label: 'Excel', group: 'download' },
      { label: 'Как текст', group: 'copy' },
    ]

    expect(groupItems(items).map((item) => item.label)).toEqual([
      'Как текст',
      'Excel',
      'Выбрать ячейку',
    ])
  })

  it('keeps the order of the items inside a group', () => {
    const items: Item[] = [
      { label: 'CSV', group: 'download' },
      { label: 'Excel', group: 'download' },
    ]

    const grouped: GroupedItem<Item>[] = groupItems(items)
    expect(grouped.map((item) => item.label)).toEqual(['CSV', 'Excel'])
    expect(MENU_GROUPS).toEqual(['copy', 'download', 'read'])
  })
})
