import { QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { queryClient } from './api/queryClient'
import { router } from './router'
import './styles.css'

const container = document.getElementById('root')
if (!container) throw new Error('index.html must provide #root')

/**
 * This page owns the window's scroll.
 *
 * A router resets the window to the top for a new screen, and a dialogue restores the
 * paragraph a reload found the reader in. Both are decisions of the app, and the browser's
 * own restoration lands on top of them — asynchronously, after the restore has been done,
 * which reads as the page scrolling by itself a second after it appeared.
 */
if ('scrollRestoration' in history) history.scrollRestoration = 'manual'

createRoot(container).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
)
