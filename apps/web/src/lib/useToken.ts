import { useSyncExternalStore } from 'react'

import { getToken, subscribeToken } from './token'

/** Reads the token store and re-renders when another screen sets or clears it. */
export function useToken(): string | null {
  return useSyncExternalStore(subscribeToken, getToken, () => null)
}
