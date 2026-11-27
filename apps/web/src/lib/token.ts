const LEGACY_STORAGE_KEY = 'ocrrag.token'
const listeners = new Set<() => void>()

// Remove the legacy XSS-readable bearer as soon as the module is loaded. Other UI
// preferences continue to use localStorage; credentials never do.
if (typeof window !== 'undefined') {
  try {
    window.localStorage.removeItem(LEGACY_STORAGE_KEY)
  } catch {
    // Storage may be disabled; no bearer is read from it in the first place.
  }
}

let current: string | null = null

export function getToken(): string | null {
  return current
}

/** The bearer lives only in this tab's JS memory. */
export function setToken(next: string | null): void {
  const value = next?.trim() || null
  if (value === current) return
  current = value
  for (const listener of listeners) listener()
}

export function subscribeToken(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
