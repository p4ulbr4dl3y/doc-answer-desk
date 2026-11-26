/**
 * The words an access screen needs, kept out of the component.
 *
 * A key is an object with four facts a person reads - who it is, what it may do, when it was
 * last used, and whether it still works - and each fact has exactly one honest sentence
 * here. Nothing in this file invents a number: a counter that is zero prints nothing, and a
 * key that was never used says so instead of showing a date-shaped dash.
 */

import type { KeyTtlDays, KeyUsage, KeyView } from '@/api/types'
import { BOUNDS, SCOPES } from './wire'

import { daysBetween, formatDay, plural } from './format'

/**
 * The second preset: short enough to be a trial, long enough to be useful. It is a display
 * choice, not a server rule — the server bounds the ceiling, not the ladder a form offers.
 */
const SHORT_KEY_TTL_DAYS = 30

/** What a screen offers before `/v1/info` has answered: the generated constants. */
export const DEFAULT_KEY_TTL: KeyTtlDays = {
  default: BOUNDS.defaultKeyTtlDays,
  max: BOUNDS.maxKeyTtlDays,
}

/**
 * The rights a key can be granted, as the server closes them (`KNOWN_SCOPES`).
 *
 * The list is generated into `lib/wire.ts`, not restated here: a scope the server
 * accepts and this screen does not draw is a right nobody can grant, and the two lists
 * used to drift in exactly that direction (ADR-0077).
 */
export type Scope = (typeof SCOPES)[number]

export type ScopeChoice = {
  value: Scope
  label: string
  /** Only where the label alone would not say what the right lets a person do. */
  detail?: string
}

const SCOPE_WORDS: Record<string, Omit<ScopeChoice, 'value'>> = {
  // No detail: "Вопросы" on this screen can only mean asking the corpus.
  ask: { label: 'Вопросы' },
  search: { label: 'Поиск', detail: 'Искать фрагменты без ответа' },
  ingest: { label: 'Загрузка', detail: 'Добавлять документы и запускать обработку' },
  'sessions:read': { label: 'История', detail: 'Читать свои диалоги' },
  'sessions:write': { label: 'Правка диалогов', detail: 'Переименовывать и удалять свои диалоги' },
  // One right, two readers: the quality desk and the review queue share it because both
  // are "a specialist reads what a person said". The word names the desk, because that is
  // the screen a key is made for; "Отзывы" alone described a screen nobody was opening.
  'feedback:read': {
    label: 'Служба качества',
    detail: 'Читать отзывы и обращения, публиковать разъяснения (с правом загрузки)',
  },
  'keys:admin': {
    label: 'Управление ключами',
    detail: 'Выдавать, менять и отзывать ключи',
  },
}

function scopeChoiceOf(value: Scope): ScopeChoice {
  const words = SCOPE_WORDS[value]
  return words ? { value, ...words } : { value, label: value }
}

/**
 * Every right the server knows, in the order the wire declares, said in words a reader of
 * the access screen can act on. A scope this build has no sentence for is not hidden: it
 * is offered under its own token, so a new server-side right is still grantable before the
 * screen learns to describe it.
 */
export const SCOPE_CHOICES: readonly ScopeChoice[] = SCOPES.map((value) => scopeChoiceOf(value))

export const ALL_SCOPES: readonly Scope[] = SCOPE_CHOICES.map((choice) => choice.value)

/** What a key gets before anyone touches the boxes: everything an ordinary reader needs. */
export const DEFAULT_SCOPES: readonly Scope[] = ['ask', 'search', 'sessions:read', 'sessions:write']

const WORDS: Record<string, string> = {
  ask: 'вопросы',
  search: 'поиск',
  ingest: 'загрузка',
  'sessions:read': 'история',
  'sessions:write': 'правка диалогов',
  'feedback:read': 'отзывы',
  'keys:admin': 'управление ключами',
}

export function scopeLabel(scope: string): string {
  const choice = SCOPE_CHOICES.find((item) => item.value === scope)
  return choice?.label ?? scope
}

/** The rights cell: the whole set reads as one word, anything narrower as a short list. */
export function rightsLabel(scopes: readonly string[]): string {
  if (scopes.length === 0) return 'ничего'
  if (ALL_SCOPES.every((scope) => scopes.includes(scope))) return 'полный доступ'
  return scopes.map((scope) => WORDS[scope] ?? scope).join(', ')
}

/**
 * What a key did, as one line under its name. Silent when it never did anything: the last
 * used column already says "ни разу", and a line of zeros is noise agreeing with it.
 */
export function usageLine(usage: KeyUsage | undefined): string | null {
  if (!usage) return null
  const parts: string[] = []
  if (usage.questions > 0) {
    parts.push(`${usage.questions} ${plural(usage.questions, 'вопрос', 'вопроса', 'вопросов')}`)
  }
  if (usage.searches > 0) {
    parts.push(`${usage.searches} ${plural(usage.searches, 'поиск', 'поиска', 'поисков')}`)
  }
  if (usage.uploads > 0) {
    parts.push(`${usage.uploads} ${plural(usage.uploads, 'загрузка', 'загрузки', 'загрузок')}`)
  }
  // A refusal is either a key with the wrong rights or a client that asks too much: both are
  // the administrator's business, and neither is visible anywhere else on the screen.
  if (usage.refusals > 0) {
    parts.push(`${usage.refusals} ${plural(usage.refusals, 'отказ', 'отказа', 'отказов')}`)
  }
  return parts.length > 0 ? parts.join(' · ') : null
}

/**
 * The day a key was issued. A column, not a caption: "ни разу" needs a starting point, and
 * five rows that were all issued on the same day should say so once each, not five times in
 * five different wordings.
 */
export function createdLabel(key: KeyView, now = new Date()): string {
  const created = new Date(key.created_at)
  return Number.isNaN(created.getTime()) ? '' : formatDay(created, now)
}

/**
 * When a key was last used. Days, not clock times: an administrator deciding whether a key
 * is still needed does not care about the minute, and a table cell cannot hold it anyway.
 */
export function lastUsedLabel(value: string | null | undefined, now = new Date()): string {
  if (!value) return 'ни разу'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'ни разу'
  const days = daysBetween(date, now)
  if (days <= 0) return 'сегодня'
  if (days === 1) return 'вчера'
  if (days < 7) return `${days} ${plural(days, 'день', 'дня', 'дней')} назад`
  return formatDay(date, now)
}

/** Whether the key still works, in the same cell as its end date. */
export function stateLabel(key: KeyView, now = new Date()): string {
  if (key.status === 'revoked') return 'отозван'
  if (key.expires_at) {
    const date = new Date(key.expires_at)
    if (Number.isNaN(date.getTime())) return 'бессрочно'
    return key.status === 'expired' ? `истёк ${formatDay(date, now)}` : `до ${formatDay(date, now)}`
  }
  return 'бессрочно'
}

/**
 * The one aggregate number the screen prints, and only when it is not zero: a line saying
 * "0 keys are stale" is a sentence about the absence of a problem.
 */
export function staleLine(count: number): string | null {
  if (count <= 0) return null
  // The threshold is the fact - no row prints it - and the clause is what to do about it.
  const which = plural(
    count,
    'ключ не использовался больше 30 дней',
    'ключа не использовались больше 30 дней',
    'ключей не использовались больше 30 дней',
  )
  const what = plural(count, 'такой можно отозвать', 'такие можно отозвать', 'такие можно отозвать')
  return `${count} ${which} — ${what}`
}

/**
 * The lifetimes a form offers: the documented default and the shortest useful one.
 *
 * A deployment may lower the ceiling (`OCRAG_KEYS_MAX_TTL_DAYS`), and the server then issues
 * the shorter of the two — so the presets are clipped to what `/v1/info` reports, and the
 * form never proposes a lifetime the service would refuse with `KeyInvalid`.
 */
export type ExpiryChoice = 'short' | 'default'

export type ExpiryPreset = { choice: ExpiryChoice; days: number }

/** How long a key lives when nobody said: the server's number, or the documented one. */
export function expiryDays(choice: ExpiryChoice, ttl: KeyTtlDays): number {
  const longest = Math.max(1, ttl.max)
  const wanted = choice === 'short' ? SHORT_KEY_TTL_DAYS : ttl.default
  return Math.min(wanted, longest)
}

/**
 * The presets this deployment can actually issue, longest first.
 *
 * One preset when the ceiling is at or below the short one: a list that offers the same
 * lifetime twice is a choice that is not a choice.
 */
export function expiryPresets(ttl: KeyTtlDays): ExpiryPreset[] {
  const longest = expiryDays('default', ttl)
  const presets: ExpiryPreset[] = [{ choice: 'default', days: longest }]
  const short = expiryDays('short', ttl)
  if (short < longest) presets.push({ choice: 'short', days: short })
  return presets
}

/** A chosen preset, turned into the instant the key stops working. */
export function expiryFrom(choice: ExpiryChoice, ttl: KeyTtlDays, now = new Date()): string {
  const days = expiryDays(choice, ttl)
  return new Date(now.getTime() + days * 86_400_000).toISOString()
}

/** Newest first, because the question is "what changed lately", not "how it began". */
export function sortKeys(keys: readonly KeyView[]): KeyView[] {
  return [...keys].sort((left, right) => right.created_at.localeCompare(left.created_at))
}

/**
 * The one sentence the screen opens with: how many keys there are, how many no longer work,
 * and the one thing worth doing about them. Every count is taken from the rows on screen, so
 * a half-loaded list cannot make it claim more than it shows.
 */
export function summaryLine(keys: readonly KeyView[], stale: number): string | null {
  if (keys.length === 0) return null
  const parts = [`${keys.length} ${plural(keys.length, 'ключ', 'ключа', 'ключей')}`]
  const revoked = keys.filter((key) => key.status === 'revoked').length
  if (revoked > 0) parts.push(`${revoked} ${plural(revoked, 'отозван', 'отозваны', 'отозваны')}`)
  const idle = staleLine(stale)
  if (idle) parts.push(idle)
  return parts.join(' · ')
}
