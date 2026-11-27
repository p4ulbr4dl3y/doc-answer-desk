import type { Panel } from '@/lib/popover'

/**
 * Where a panel sits relative to the card it grows from.
 *
 * The floating panel starts at `lg`: that is where the composer gets a column of its own
 * and the rail of recent dialogues stands beside it. Below that the layout is one column,
 * so a floating panel would fall on the section under the composer; there the panel opens
 * inside the card instead (ADR-0111).
 */
export const PANEL_PLACE: Record<Panel['side'], string> = {
  up: 'lg:bottom-full lg:mb-2',
  down: 'lg:top-full lg:mt-2',
  over: 'lg:bottom-0',
}
