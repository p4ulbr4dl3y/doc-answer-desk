/**
 * The row's geometry, written once: the heading and the cells are the same six columns, and
 * two copies of that list drift the first time a column changes.
 *
 * The last fact column is a minimum, not a width: `истёк 1 сентября` is longer than the
 * 7rem its neighbours use, and a fixed track let it run into the row's menu (DESIGN §11:
 * the reader must be able to reach the action). The track grows; the name column, which
 * already truncates and carries a title, is the one that gives.
 */
export const COLUMNS =
  'md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_6.5rem_7rem_minmax(7rem,auto)_2.25rem]'
