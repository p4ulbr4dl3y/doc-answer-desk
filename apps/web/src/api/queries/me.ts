import { useQuery } from '@tanstack/react-query'

import * as api from '@/api/client'
import { restoreSession } from '@/lib/session'
import { meKeys } from '@/api/keys'
import type { MeResponse } from '@/api/types'

/** `*` is the local principal; a token deployment names each scope explicitly. */
export function can(me: MeResponse | undefined, scope: string): boolean {
  return Boolean(me?.scopes.some((value) => value === '*' || value === scope))
}

export function useMe() {
  return useQuery({
    queryKey: meKeys.all,
    queryFn: async () => {
      await restoreSession()
      return api.me()
    },
    staleTime: 60_000,
  })
}
