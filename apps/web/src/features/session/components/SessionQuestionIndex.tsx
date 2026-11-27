import type { ComponentProps } from 'react'

import { QuestionIndex } from '@/components/QuestionIndex'

/** Keep the index in the left margin when the verification dock occupies the right. */
export function SessionQuestionIndex({
  visible,
  hasDock,
  ...index
}: ComponentProps<typeof QuestionIndex> & { visible: boolean; hasDock: boolean }) {
  if (!visible) return null
  return (
    <aside className={hasDock ? 'hidden 2xl:order-1 2xl:block' : 'hidden lg:block'}>
      <QuestionIndex {...index} />
    </aside>
  )
}
