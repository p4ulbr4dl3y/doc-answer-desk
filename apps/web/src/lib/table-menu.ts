/**
 * The table's actions, grouped.
 *
 * The menu had grown to six items in one flat list, and three of them were different kinds
 * of act: a copy, a download, a way of reading the table. A list where "Скачать CSV" sits
 * between "Копировать как Markdown" and "Выбрать ячейку" is a list the reader has to read in
 * full every time; a group is a list the reader can skip.
 *
 * The labels are short on purpose. The menu is `w-max` with `whitespace-nowrap`, so a label
 * long enough to wrap is a label that widens the panel past a 320px phone.
 */

export type MenuGroup = 'copy' | 'download' | 'read'

export type GroupedItem<Item> = Item & { group: MenuGroup }

/** The order the groups stand in: take the table, take the file, change how it reads. */
export const MENU_GROUPS: readonly MenuGroup[] = ['copy', 'download', 'read']

/**
 * The items in group order, each marked with its group.
 *
 * Sorting here rather than at each call site keeps the call site a list of what the actions
 * do: a new action names its group and lands in the right place.
 */
export function groupItems<Item extends { group: MenuGroup }>(
  items: readonly Item[],
): GroupedItem<Item>[] {
  return MENU_GROUPS.flatMap((group) => items.filter((item) => item.group === group))
}
