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
 * document after the key is gone, which is what `signOut` does. The key also has a second
 * home the page cannot reach — the HttpOnly refresh cookie — so `signOut` asks the server
 * to expire it (`POST /v1/auth/logout`); otherwise the reload would sign the reader back in.
 */

import type { MeResponse } from '@/api/types'
import { endSession } from '@/lib/session'
import { setToken } from '@/lib/token'

/**
 * The one line this menu may print about the key - or nothing.
 *
 * The rule is the panel's: a line survives only if it says something the menu does not
 * already show. A reader holding a working key opened this menu for the theme and the way
 * out; "Ключ доступа" over a button they pressed themselves was pure restatement, and the
 * scopes under it were API vocabulary for a question nobody asked.
 *
 * Three states do explain something the menu cannot show on its own:
 *
 * - `local`: there is no key to give up, which is why the exit row is missing.
 * - `token` with a name: which of several keys this browser is holding. Since keys became
 *   named objects (ADR-0041) this is identity, not bookkeeping.
 * - `token` with no scopes: the key is real, but it will not do anything.
 */
export function describeKey(me: MeResponse | undefined): string | null {
  if (!me) return null
  if (me.kind === 'local') return 'Локальный доступ без ключа'
  if (me.scopes.length === 0) return 'Ключ доступа без прав'
  return me.name ? `Ключ «${me.name}»` : null
}

/** Who may manage keys: the local process, or a key carrying `keys:admin`. */
export function canManageAccess(me: MeResponse | undefined): boolean {
  if (!me) return false
  // The local process is the machine's owner: it needs no scope to administer itself.
  if (me.kind === 'local') return true
  return me.scopes.some((scope) => scope === '*' || scope === 'keys:admin')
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
 *
 * The key goes first, so nothing more is fetched under it; then the server is asked to
 * expire the refresh cookie — without that the reload would trade the cookie for the same
 * key and the reader would still be signed in. The reload happens whether or not the server
 * answered: `endSession` has already made sure this tab will not restore the session.
 */
export async function signOut(): Promise<void> {
  clearSession()
  await endSession()
  window.location.replace('/')
}
