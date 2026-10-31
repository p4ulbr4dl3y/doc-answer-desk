import { QueryClient } from '@tanstack/react-query'

import { isUnauthorized } from '@/lib/errors'

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      refetchOnWindowFocus: false,
      // A missing or rejected credential will not fix itself; everything else gets one
      // retry, because the API is local and a cold database can hiccup once.
      retry: (failureCount, error) => !isUnauthorized(error) && failureCount < 1,
    },
    mutations: { retry: false },
  },
})
