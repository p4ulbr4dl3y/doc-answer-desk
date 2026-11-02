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

/** Scope names are API vocabulary; the reader gets the work, not the verb. */
const SCOPE_LABELS: Record<string, string> = {
  ask: 'вопросы',
  search: 'поиск',
  ingest: 'загрузка и правка',
  'sessions:write': 'диалоги',
}

/**
 * Scopes in the order a reader reaches for them. An unknown scope is printed as it is
 * rather than dropped: a key that can do something we did not name must still say so.
 */
export function scopeLabels(scopes: readonly string[]): string[] {
  const known = Object.keys(SCOPE_LABELS).filter((scope) => scopes.includes(scope))
  const unknown = scopes.filter((scope) => !(scope in SCOPE_LABELS))
  return [...known.flatMap((scope) => SCOPE_LABELS[scope] ?? []), ...unknown]
}

/**
 * One line that answers "what is this key", sized for a menu row. A key with no scopes is
 * a fact, not an error state: the server still answers `/me`.
 */
export function describeKey(me: MeResponse | undefined): string {
  if (!me) return 'Проверяю ключ…'
  if (me.kind === 'local') return 'Локальный доступ без ключа'
  const labels = scopeLabels(me.scopes)
  return labels.length > 0 ? `Ключ доступа: ${labels.join(', ')}` : 'Ключ доступа без прав'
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
