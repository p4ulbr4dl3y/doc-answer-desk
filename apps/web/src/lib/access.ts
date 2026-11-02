/**
 * The words an access screen needs, kept out of the component.
 *
 * A key is an object with four facts a person reads - who it is, what it may do, when it was
 * last used, and whether it still works - and each fact has exactly one honest sentence
 * here. Nothing in this file invents a number: a counter that is zero prints nothing, and a
 * key that was never used says so instead of showing a date-shaped dash.
 */

import type { KeyUsage, KeyView } from '@/api/types'

import { formatWhen, plural } from './format'

export type Scope = 'ask' | 'search' | 'ingest' | 'sessions:read' | 'sessions:write' | 'keys:admin'

export type ScopeChoice = {
  value: Scope
  label: string
  detail: string
}

/** Ordered the way a key grows: what it can do, then what it administers. */
export const SCOPE_CHOICES: readonly ScopeChoice[] = [
  { value: 'ask', label: 'Вопросы', detail: 'Задавать вопросы по корпусу' },
  { value: 'search', label: 'Поиск', detail: 'Искать фрагменты без ответа' },
  { value: 'ingest', label: 'Загрузка', detail: 'Добавлять документы и запускать обработку' },
  { value: 'sessions:read', label: 'История', detail: 'Читать свои диалоги' },
  {
    value: 'sessions:write',
    label: 'Правка диалогов',
    detail: 'Переименовывать и удалять свои диалоги',
  },
  { value: 'keys:admin', label: 'Управление ключами', detail: 'Выдавать, менять и отзывать ключи' },
]

export const ALL_SCOPES: readonly Scope[] = SCOPE_CHOICES.map((choice) => choice.value)

/** What a key gets before anyone touches the boxes: everything an ordinary reader needs. */
export const DEFAULT_SCOPES: readonly Scope[] = ['ask', 'search', 'sessions:read', 'sessions:write']

const WORDS: Record<Scope, string> = {
  ask: 'вопросы',
  search: 'поиск',
  ingest: 'загрузка',
  'sessions:read': 'история',
  'sessions:write': 'правка диалогов',
  'keys:admin': 'управление ключами',
}

export function scopeLabel(scope: string): string {
  const choice = SCOPE_CHOICES.find((item) => item.value === scope)
  return choice?.label ?? scope
}

/** The rights cell: the whole set reads as one word, anything narrower as a short list. */
export function rightsLabel(scopes: readonly string[]): string {
  if (scopes.length === 0) return 'ничего'
  if (ALL_SCOPES.every((scope) => scopes.includes(scope))) return 'всё'
  return scopes.map((scope) => WORDS[scope as Scope] ?? scope).join(', ')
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
  return parts.length > 0 ? parts.join(' · ') : null
}

function dayMonth(date: Date, now: Date): string {
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  }).format(date)
}

/**
 * When a key was last used. Days, not clock times: an administrator deciding whether a key
 * is still needed does not care about the minute, and a table cell cannot hold it anyway.
 */
export function lastUsedLabel(value: string | null | undefined, now = new Date()): string {
  if (!value) return 'ни разу'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'ни разу'
  const midnight = (moment: Date) =>
    new Date(moment.getFullYear(), moment.getMonth(), moment.getDate()).getTime()
  const days = Math.round((midnight(now) - midnight(date)) / 86_400_000)
  if (days <= 0) return 'сегодня'
  if (days === 1) return 'вчера'
  if (days < 7) return `${days} ${plural(days, 'день', 'дня', 'дней')} назад`
  return dayMonth(date, now)
}

/** Whether the key still works, in the same cell as its end date. */
export function stateLabel(key: KeyView, now = new Date()): string {
  if (key.status === 'revoked') return 'отозван'
  if (key.expires_at) {
    const date = new Date(key.expires_at)
    if (Number.isNaN(date.getTime())) return 'бессрочно'
    return key.status === 'expired' ? `истёк ${dayMonth(date, now)}` : `до ${dayMonth(date, now)}`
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

export type ExpiryChoice = 'never' | '90d'

export const EXPIRY_HORIZON_DAYS = 90

/** A preset in days, turned into the moment the key stops working. */
export function expiryFrom(choice: ExpiryChoice, now = new Date()): string | null {
  if (choice === 'never') return null
  return new Date(now.getTime() + EXPIRY_HORIZON_DAYS * 86_400_000).toISOString()
}

/** Newest first, because the question is "what changed lately", not "how it began". */
export function sortKeys(keys: readonly KeyView[]): KeyView[] {
  return [...keys].sort((left, right) => right.created_at.localeCompare(left.created_at))
}

const ACTIONS: Record<string, string> = {
  create: 'создан',
  update: 'изменён',
  rotate: 'секрет сменён',
  revoke: 'отозван',
}

/**
 * Who did it, in the words the screen already uses: a key is its name, and the deployment
 * file is "файл ключей" because that is what an administrator can actually open.
 */
export function actorLabel(actor: string, keys: readonly KeyView[]): string {
  if (actor.startsWith('key:')) {
    const id = actor.slice('key:'.length)
    return keys.find((key) => key.id === id)?.name ?? 'ключ'
  }
  if (actor.startsWith('token:') || actor === 'local' || actor === '') return 'файл ключей'
  return actor
}

/**
 * One line of the journal: when, what, which key, by whom. Reading like a log is honest -
 * it is a log - and the order is the order a person reads a change.
 */
export function auditLine(
  event: { at: string; action: string; name: string; actor: string },
  keys: readonly KeyView[],
  now = new Date(),
): string {
  const action = ACTIONS[event.action] ?? event.action
  return `${formatWhen(event.at, now)} · ${action} · «${event.name}» · ${actorLabel(event.actor, keys)}`
}
