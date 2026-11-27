import type { ReactNode } from 'react'

/**
 * The small vocabulary of actions, drawn in the document's own hand. No icon package:
 * these paths are part of the interface, inherit its ink and add no runtime dependency.
 * An icon is decoration; its button carries the name (ADR-0107).
 */
const GLYPHS = {
  eye: (
    <>
      <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  eyeOff: (
    <>
      <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
      <path d="m3 3 18 18" />
    </>
  ),
  check: <path d="m5 12 4.5 4.5L19 7" />,
  close: <path d="m6 6 12 12M6 18 18 6" />,
  pencil: (
    <>
      <path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-3-3L5 17v3Z" />
      <path d="m14.5 5.5 4 4" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="6.5" />
      <path d="m16 16 4.5 4.5" />
    </>
  ),
  attach: <path d="M8 12.5l6.2-6.2a2.5 2.5 0 0 1 3.5 3.5l-7.4 7.4a4 4 0 0 1-5.7-5.7l7.1-7.1" />,
  send: <path d="M12 20V4m-6 6 6-6 6 6" />,
  stop: <rect x="7" y="7" width="10" height="10" fill="currentColor" stroke="none" />,
  thumbUp: (
    <path d="M7 10v10H3V10h4Zm0 0 4-7c2 0 3 1 2 4l-1 3h6a2 2 0 0 1 2 2l-1 6a2 2 0 0 1-2 2H7" />
  ),
  thumbDown: (
    <path d="M7 14V4H3v10h4Zm0 0 4 7c2 0 3-1 2-4l-1-3h6a2 2 0 0 0 2-2l-1-6a2 2 0 0 0-2-2H7" />
  ),
  outline: <path d="M4 4v14M4 6h4M4 12h4M8 18h4M8 6h12M8 12h12M12 18h8" />,
  retry: <path d="M20 4v6h-6M20 10a8 8 0 1 0 .2 4" />,
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" />
      <path d="M15 5.5A1.5 1.5 0 0 0 13.5 4h-8A1.5 1.5 0 0 0 4 5.5v8A1.5 1.5 0 0 0 5.5 15" />
    </>
  ),
  loading: <path d="M21 12a9 9 0 0 0-9-9" />,
  chevronDown: <path d="m6 9 6 6 6-6" />,
} satisfies Record<string, ReactNode>

export type IconName = keyof typeof GLYPHS

export function Icon({ name, className = 'size-4' }: { name: IconName; className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`pointer-events-none shrink-0 ${className}`}
      aria-hidden="true"
      focusable="false"
    >
      {GLYPHS[name]}
    </svg>
  )
}
