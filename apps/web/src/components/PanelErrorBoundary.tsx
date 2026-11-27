import { Component } from 'react'
import type { ReactNode } from 'react'

import { ErrorNotice } from './ErrorNotice'

type Props = {
  title?: string
  /** Clears a previous error when the caller switches to another source, turn, or hit. */
  resetKey?: string | number
  /** Layout class applied only to the fallback container so normal renders add zero wrappers. */
  fallbackClassName?: string
  children: ReactNode
}

type State = {
  error: unknown
}

/**
 * Isolates a secondary surface or individual block from breaking the whole route.
 *
 * Route-level `ScreenError` catches unhandled screen crashes, while a panel such as the
 * verification dock, a table preview, or a single malformed turn degrades in place so the
 * reader keeps the rest of the screen and any unsent question.
 */
export class PanelErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: unknown): State {
    return { error }
  }

  componentDidUpdate(prevProps: Props) {
    if (this.state.error !== null && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null })
    }
  }

  render() {
    if (this.state.error !== null) {
      const notice = (
        <ErrorNotice
          error={this.state.error}
          title={this.props.title ?? 'Не удалось отобразить блок'}
          onRetry={() => this.setState({ error: null })}
        />
      )
      return this.props.fallbackClassName ? (
        <div className={this.props.fallbackClassName}>{notice}</div>
      ) : (
        notice
      )
    }
    return this.props.children
  }
}
