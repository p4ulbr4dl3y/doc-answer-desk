import type { Panel } from '@/lib/popover'

/** Where a panel sits relative to the card it grows from. */
export const PANEL_PLACE: Record<Panel['side'], string> = {
  up: 'md:bottom-full md:mb-2',
  down: 'md:top-full md:mt-2',
  over: 'md:bottom-0',
}
