/**
 * Who the reader is, and how they stop being them.
 *
 * There are no accounts here, only keys: `MeResponse` says `local` (the server runs without
 * auth on loopback) or `token` (a bearer key, with scopes). So the global menu is a key
 * menu, and signing out means dropping that key - not navigating somewhere.
 *
 * The rule the session follows: **the room survives the session, the data does not.** The
 * theme and the scan tone are device preferences and stay; the key, the query cache, the
 * open streams and the blobs of pages belong to the key that fetched them and must not be
 * reachable after it is gone. The cheapest way to be sure of the last three is to reload the
 * document after the key is gone, which is what `signOut` does.
 */

import type { MeResponse } from '@/api/types'
import { setToken } from '@/lib/token'

/**
 * The one line this menu may print about the key - or nothing.
 *
 * The rule is the panel's: a line survives only if it says something the menu does not
 * already show. A reader holding a working key opened this menu for the theme and the way
 * out; "Ключ доступа" over a key button that they pressed themselves was pure restatement,
 * and the scopes under it were API vocabulary for a question nobody asked. Two states do
 * explain something the menu cannot show on its own:
 *
 * - `local`: there is no key to give up, which is why the exit row is missing.
 * - `token` with no scopes: the key is real, but it will not do anything.
 */
export function describeKey(me: MeResponse | undefined): string | null {
  if (!me) return null
  if (me.kind === 'local') return 'Локальный доступ без ключа'
  return me.scopes.length > 0 ? null : 'Ключ доступа без прав'
}

/** A local server has nothing to leave: the row would be a button that does nothing. */
export function canSignOut(me: MeResponse | undefined): boolean {
  return me?.kind === 'token'
}

/**
 * Drops the key. Everything else keyed to the session - the query cache, the live answer
 * streams, the blob URLs of pages - lives in memory and dies with `signOut`'s reload.
 */
export function clearSession(): void {
  setToken(null)
}

/**
 * Leaves. A reload, not a route change: a document that never unmounts cannot be trusted to
 * have forgotten an answer it fetched under a key the reader just gave up.
 */
export function signOut(): void {
  clearSession()
  window.location.replace('/')
}
