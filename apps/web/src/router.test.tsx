// @vitest-environment jsdom
import { createMemoryHistory, createRouter } from '@tanstack/react-router'
import { describe, expect, it } from 'vitest'

import { routeTree } from './router'

/**
 * A URL is untrusted input like any other: a bookmark can outlive the session it names, and
 * a link can be edited by hand. The rule for a session id is the server's
 * (`PATTERNS.sessionId`), so a path that breaks it cannot name a dialogue. The guard runs
 * before the screen exists, which is why the screen's own match never loads: the router
 * draws the not-found page instead of asking the API about a session nobody minted.
 */
async function sessionMatchStatus(path: string): Promise<string | undefined> {
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
    defaultErrorComponent: () => null,
  })
  await router.load()
  return router.state.matches.find((match) => match.routeId === '/chat/$sessionId')?.status
}

describe('the session route', () => {
  it('never loads the dialogue from a path that cannot name a session', async () => {
    expect(await sessionMatchStatus('/chat/not%20a%20session')).not.toBe('success')
  })

  it('never loads the dialogue from an id longer than the server accepts', async () => {
    expect(await sessionMatchStatus(`/chat/${'a'.repeat(129)}`)).not.toBe('success')
  })

  it('loads the dialogue from an id the server would accept', async () => {
    expect(await sessionMatchStatus('/chat/0f8fad5b-d9cb-469f-a165-70867728950e')).toBe('success')
  })
})
