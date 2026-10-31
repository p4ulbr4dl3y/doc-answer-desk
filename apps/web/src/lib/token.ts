const STORAGE_KEY = 'ocrrag.token'
const listeners = new Set<() => void>()

function read(): string | null {
  if (typeof window === 'undefined') return null
  try {
    return window.localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

let current = read()

export function getToken(): string | null {
  return current
}

/**
 * The token is the only secret the client holds: `null` means "no token", which is a
 * valid state when the API runs in `off` auth mode on loopback.
 */
export function setToken(next: string | null): void {
  const value = next?.trim() || null
  if (value === current) return
  current = value
  try {
    if (value) window.localStorage.setItem(STORAGE_KEY, value)
    else window.localStorage.removeItem(STORAGE_KEY)
  } catch {
    // Private mode or a blocked storage: the token still lives for this tab.
  }
  for (const listener of listeners) listener()
}

export function subscribeToken(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
