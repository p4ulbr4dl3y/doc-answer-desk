/**
 * The row's geometry, written once: the heading and the cells are the same six columns.
 *
 * Fixed tracks for facts (6.5rem, 7rem, 10.5rem) guarantee that header and row columns
 * align pixel-perfectly without auto-sizing drift between separate grid containers.
 */
export const COLUMNS =
  'md:grid-cols-[minmax(0,1.2fr)_minmax(0,0.9fr)_6.5rem_7rem_10.5rem_2.25rem]'
