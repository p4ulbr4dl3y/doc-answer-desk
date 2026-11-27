import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'
import type { InfiniteData } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import * as api from '@/api/client'
import { sessionKeys } from '@/api/keys'
import { askStream, attachStream } from '@/api/stream'
import type { AskStreamBody, AskStreamEvent } from '@/api/stream'
import type { AskResponse, Citation, SessionDetail } from '@/api/types'
import { ApiError, isCancelled } from '@/lib/errors'
import { sameQuestion, stoppedTurn } from '@/lib/session'

/** Newest dialogues first; `before` walks the whole journal, not a fixed tail.
 *
 * `q` narrows the history on the server, before the cursor: the column shows twenty rows,
 * and a filter applied to those twenty would answer «не найдено» about dialogues it never
 * looked at. The previous page stays on screen while the next answer travels
 * (`keepPreviousData`), so typing does not blink the list out and back in.
 */
export function useSessions(limit = 20, options: { enabled?: boolean; q?: string } = {}) {
  const needle = (options.q ?? '').trim()
  return useInfiniteQuery({
    queryKey: sessionKeys.list(limit, needle),
    queryFn: ({ pageParam }) => api.listSessions({ before: pageParam, limit, q: needle }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
    enabled: options.enabled ?? true,
    placeholderData: keepPreviousData,
  })
}

/**
 * Older messages are fetched backwards from the newest page (`before` is a `seq`).
 * Pages are therefore newest-first; the screen flattens them in reverse to render a
 * dialogue in reading order.
 */
export function useSession(sessionId: string, limit = 30) {
  return useInfiniteQuery({
    queryKey: sessionKeys.one(sessionId),
    queryFn: ({ pageParam }) => api.sessionDetail(sessionId, { before: pageParam, limit }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
    enabled: sessionId.length > 0,
  })
}

export type LiveStep = {
  step: number
  /** A move's name as the answerer reported it; `StepKind` is the set this build knows. */
  kind: string
  query: string
  hits: Citation[]
  durationMs: number
}

export type LiveTurn = {
  /** The question as typed, shown above the stream so the screen is not blank. */
  query: string
  steps: LiveStep[]
  text: string
  /**
   * The refusal the first pass streamed, kept when the second pass empties `text`.
   *
   * Both passes write into one string, and a refusal followed by an answer would read as
   * one paragraph that answers its own first sentence. The hand-off splits them.
   */
  firstRefusal: string
  /** Set when the hand-off step arrives: the deeper answerer is running now. */
  deep: { startedAt: number } | null
  /** The last moment the stream said anything: a silent stream is a stuck turn. */
  lastEventAt: number
  phase: 'streaming' | 'done' | 'stopped'
  messageSeq: number
  questionSeq: number
  answer: AskResponse | null
  /**
   * The request that produced this turn, so a retry repeats it instead of guessing it.
   *
   * `null` for a turn this screen joined: the journal keeps the question, not the knobs it
   * was asked with (`k`, documents, the escalation door), so a rebuilt request would ask a
   * different question and answer `409` while the turn it wanted to nudge still runs.
   */
  request: AskStreamBody | null
  /** Epoch ms the turn started: the live line counts its own wait, not the page's. */
  startedAt: number
}

function withStep(steps: LiveStep[], event: Extract<AskStreamEvent, { type: 'step' }>): LiveStep[] {
  const next: LiveStep = {
    step: event.step,
    kind: event.kind,
    query: event.query,
    hits: [],
    durationMs: 0,
  }
  return [...steps.filter((item) => item.step !== event.step), next].sort(
    (left, right) => left.step - right.step,
  )
}

function withHits(steps: LiveStep[], event: Extract<AskStreamEvent, { type: 'hits' }>): LiveStep[] {
  const found: LiveStep = {
    step: event.step,
    kind: event.kind,
    query: event.query,
    hits: event.hits,
    durationMs: event.durationMs,
  }
  const known = steps.some((item) => item.step === event.step)
  return known
    ? steps.map((item) => (item.step === event.step ? found : item))
    : [...steps, found].sort((left, right) => left.step - right.step)
}

/**
 * Ask one question and watch the turn: steps arrive, then text, then the whole answer.
 *
 * The streamed text is a preview; `answer` is the truth. Keeping both means a client that
 * missed every delta still ends with exactly what the journal recorded. A stop freezes the
 * preview instead of clearing it: the server closes the turn in the journal, and until
 * that record arrives the screen must not pretend the question was never asked.
 */
export function useLiveAsk() {
  const client = useQueryClient()
  const inFlight = useRef<AbortController | null>(null)
  const asked = useRef<string | null>(null)
  const [live, setLive] = useState<LiveTurn | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [pending, setPending] = useState(false)

  // StrictMode mounts, unmounts and remounts a screen in development. Aborting in that
  // unmount would kill the question the screen had just started, and the journal would
  // keep a turn nobody asked to stop. The abort therefore waits one microtask: a real
  // unmount has no second mount to cancel it, a StrictMode one does.
  const mounted = useRef(0)
  useEffect(() => {
    mounted.current += 1
    const generation = mounted.current
    return () => {
      queueMicrotask(() => {
        if (mounted.current !== generation) return
        inFlight.current?.abort()
      })
    }
  }, [])

  const cancel = useCallback(() => {
    const session = asked.current
    const watching = inFlight.current !== null
    // The turn does not belong to this stream any more: aborting only stops watching.
    // Stopping the work is the server's call, and it writes the ending in the journal.
    inFlight.current?.abort()
    inFlight.current = null
    setPending(false)
    setLive((prev) => (prev && (watching || prev.phase === 'done') ? stoppedTurn(prev) : null))
    if (!session) return
    void api
      .stopTurn(session)
      .catch(() => undefined)
      // The stop is journaled by the server, so the dialogue has to be read again to show
      // the record it wrote instead of the frozen preview.
      .finally(() => {
        void client.invalidateQueries({ queryKey: sessionKeys.one(session) })
      })
  }, [client])

  /**
   * One turn, however it was opened: asking starts it, attaching joins one already on its
   * way. Both are only viewers — the question is durable before the first frame — so the
   * same event handling applies, and leaving never cancels the work.
   */
  const followTurn = useCallback(
    async (
      open: (signal: AbortSignal) => AsyncGenerator<AskStreamEvent>,
      body: AskStreamBody,
      options: { quietNotFound?: boolean; startedAt?: number; joined?: boolean } = {},
    ): Promise<AskResponse | null> => {
      inFlight.current?.abort()
      const controller = new AbortController()
      inFlight.current = controller
      asked.current = body.session ?? null
      setError(null)
      setPending(true)
      setLive({
        query: body.query.trim(),
        steps: [],
        text: '',
        firstRefusal: '',
        deep: null,
        lastEventAt: Date.now(),
        phase: 'streaming',
        messageSeq: 0,
        questionSeq: 0,
        answer: null,
        // A joined turn was asked before this screen existed; its knobs are not ours to
        // invent, so it carries no request to repeat.
        request: options.joined ? null : body,
        // A turn joined late started before this screen did: the reader is waiting for
        // however long it has already been thinking, not for the last second of it.
        startedAt: options.startedAt ?? Date.now(),
      })
      // A stream that never delivers its terminal frame would sit on screen forever: the
      // live preview keeps the question under a stale notice while the journal already
      // holds the answer. The watchdog re-reads the journal once, well after any honest
      // turn finished, and stands the preview down when the record has caught up — a turn
      // that is genuinely still running has no journaled answer yet, so it is left alone.
      let watchdog: ReturnType<typeof setTimeout> | undefined
      if (body.session) {
        const sessionId = body.session
        const query = body.query.trim()
        watchdog = setTimeout(() => {
          if (inFlight.current !== controller) return
          void client
            .invalidateQueries({ queryKey: sessionKeys.one(sessionId) })
            .catch(() => undefined)
            .then(() => {
              if (inFlight.current !== controller) return
              const detail = client.getQueryData<InfiniteData<SessionDetail>>(
                sessionKeys.one(sessionId),
              )
              const messages = detail
                ? [...detail.pages].reverse().flatMap((page) => page.messages)
                : []
              const pair = messages.slice(-2)
              if (
                pair.length === 2 &&
                pair[0]?.role === 'user' &&
                pair[1]?.role === 'assistant' &&
                sameQuestion(pair[0].text, query)
              ) {
                setLive((prev) => (prev !== null && prev.phase === 'streaming' ? null : prev))
              }
            })
        }, 25000)
      }
      // A superseded turn must not write into the turn that replaced it. The check runs
      // now, not inside the updater: React may defer updaters past `finally`.
      const update = (change: (prev: LiveTurn) => LiveTurn) => {
        if (inFlight.current !== controller) return
        setLive((prev) => (prev ? change(prev) : prev))
      }
      // Re-read the dialogue after the turn lands. An invalidation alone can attach to a
      // fetch that is still in flight — a mount that fired before the journal write — and
      // cache its stale answer. Cancelling first makes the re-read start after the write.
      const reread = async (sessionId: string): Promise<void> => {
        const key = sessionKeys.one(sessionId)
        try {
          await client.cancelQueries({ queryKey: key })
        } catch {
          // Nothing to cancel: the re-read below still runs.
        }
        await client.refetchQueries({ queryKey: key })
      }
      // Answer text is gathered here and committed once per frame. A stream sends its
      // paragraphs in pieces many times smaller than a frame, and a commit per piece redraws
      // the same paragraph dozens of times a second for no reader to see.
      let queued = ''
      let frame = 0
      const flush = () => {
        if (frame) cancelAnimationFrame(frame)
        frame = 0
        if (!queued) return
        const text = queued
        queued = ''
        update((prev) => ({ ...prev, text: prev.text + text, lastEventAt: Date.now() }))
      }
      try {
        let answer: AskResponse | null = null
        for await (const event of open(controller.signal)) {
          // Everything that is not more answer text comes on the back of the text before it:
          // the frame is committed first, so a hand-off folds the whole refusal it ends.
          if (event.type !== 'delta') flush()
          if (event.type === 'step') {
            update((prev) => ({
              ...prev,
              steps: withStep(prev.steps, event),
              // The hand-off ends the first pass's text and starts the second one's. The
              // refusal is kept for the fold above the answer, so the reader can still
              // see what the deeper pass was given.
              ...(event.kind === 'escalate'
                ? {
                    text: '',
                    // A live hand-off ends the first pass's text, and those words become
                    // the fold. A joined turn gets the whole replay after this step, not
                    // before it, so there is nothing to fold yet: the answer is where its
                    // refusal is read from.
                    firstRefusal: prev.text.trim(),
                    deep: prev.deep ?? {
                      // A joined turn's deep pass began before this screen did, and the
                      // journal keeps no second timestamp: the question's own time is the
                      // only honest floor, and it is what keeps the clock from restarting
                      // at zero on every reload.
                      startedAt: options.joined ? prev.startedAt : Date.now(),
                    },
                  }
                : {}),
              lastEventAt: Date.now(),
            }))
          } else if (event.type === 'hits') {
            update((prev) => ({
              ...prev,
              steps: withHits(prev.steps, event),
              lastEventAt: Date.now(),
            }))
          } else if (event.type === 'delta') {
            queued += event.text
            if (!frame) frame = requestAnimationFrame(flush)
          } else if (event.type === 'tick') {
            // A heartbeat proves the turn is alive. It says nothing to a reader, so it moves
            // no text and no step - only the silence clock the progress list watches.
            update((prev) => ({ ...prev, lastEventAt: Date.now() }))
          } else {
            answer = event.response
            update((prev) => ({
              ...prev,
              text: event.response.answer.text,
              // A deep pass that streamed nothing still refused or answered: the fold
              // reads the final answer, not a preview the stream never sent. An empty
              // field in the record keeps whatever the stream already folded.
              firstRefusal: event.response.answer.escalation?.first_refusal || prev.firstRefusal,
              lastEventAt: Date.now(),
              phase: 'done',
              messageSeq:
                Number.isSafeInteger(event.response.message_seq) &&
                (event.response.message_seq ?? 0) > 0
                  ? event.response.message_seq!
                  : 0,
              questionSeq:
                Number.isSafeInteger(event.response.question_seq) &&
                (event.response.question_seq ?? 0) > 0
                  ? event.response.question_seq!
                  : 0,
              answer: event.response,
            }))
          }
        }
        if (inFlight.current !== controller) return null
        if (!answer) {
          // A stream that ended without an answer is a failure, not an empty answer —
          // unless the journal says otherwise. A closed connection is not a failed
          // question: the turn may have landed while its last frame was lost, and the
          // record is what the screen must show, not a notice over an answer that
          // already exists.
          if (body.session) {
            try {
              await reread(body.session)
              const settled = client.getQueryData<InfiniteData<SessionDetail>>(
                sessionKeys.one(body.session),
              )
              const settledMessages = settled
                ? [...settled.pages].reverse().flatMap((page) => page.messages)
                : []
              const settledPair = settledMessages.slice(-2)
              if (
                settledPair.length === 2 &&
                settledPair[0]?.role === 'user' &&
                settledPair[1]?.role === 'assistant' &&
                sameQuestion(settledPair[0].text, body.query.trim())
              ) {
                setLive(null)
                setError(null)
                return null
              }
            } catch {
              // The re-read failed: report the ended stream, not the re-read.
            }
          }
          // The code is what `describeError` reads; a bare `Error` fell back to the generic
          // sentence and this one never reached the screen.
          setLive(null)
          setError(
            new ApiError('Ответ не пришёл. Попробуйте ещё раз.', {
              code: 'StreamEnded',
              status: 0,
            }),
          )
          return null
        }
        // The journal is written before the stream closes, so the refetch sees the turn.
        // A turn asked without a session comes back with its new id in the answer: the
        // detail query that just mounted under that id is the one that must re-read.
        const settledId = answer.session ?? body.session
        void client.invalidateQueries({ queryKey: sessionKeys.all })
        if (settledId) {
          void reread(settledId).catch(() => undefined)
        }
        return answer
      } catch (cause) {
        if (inFlight.current !== controller) return null
        if (options.quietNotFound && cause instanceof ApiError && cause.status === 404) {
          // Nothing is in flight for this dialogue. The journal is the answer — but it may
          // have been read before the turn's ending was written, and this screen does not
          // poll: one refetch here is what turns «Ответ не получен» into the answer that
          // is already on disk.
          setLive(null)
          setPending(false)
          if (body.session) {
            void client.invalidateQueries({ queryKey: sessionKeys.one(body.session) })
          }
          return null
        }
        if (isCancelled(cause) || (cause instanceof ApiError && cause.code === 'Cancelled')) {
          // A turn stopped on purpose is not a failure: the journal records the ending,
          // and the frozen preview below is replaced by it when the refetch lands. An
          // answer already on screen stays an answer.
          setLive((prev) => (prev ? stoppedTurn(prev) : null))
          return null
        }
        setLive(null)
        setError(cause)
        // A failed turn is journaled too, with the code that ended it: the dialogue says
        // what happened after a reload even though this screen shows the notice now.
        if (body.session) {
          void client.invalidateQueries({ queryKey: sessionKeys.one(body.session) })
        }
        // The caller restores the question: a failure is not a delivered answer.
        throw cause
      } finally {
        // A frame still waiting when the turn ends belongs to the turn that is over.
        if (frame) cancelAnimationFrame(frame)
        frame = 0
        if (watchdog !== undefined) clearTimeout(watchdog)
        if (inFlight.current === controller) {
          inFlight.current = null
          setPending(false)
        }
      }
    },
    [client],
  )

  const ask = useCallback(
    (body: AskStreamBody) => followTurn((signal) => askStream(body, signal), body),
    [followTurn],
  )

  /**
   * Join the turn a dialogue is still waiting for. A reload, a back button or a second tab
   * finds the question in the journal and this stream watching it — nothing is asked twice.
   */
  const attach = useCallback(
    (session: string, query: string, startedAt?: number) =>
      followTurn(
        (signal) => attachStream(session, signal),
        { query, session },
        { quietNotFound: true, startedAt, joined: true },
      ),
    [followTurn],
  )

  return { ask, attach, cancel, live, pending, error }
}

/** Rename is an event, not a rewrite: the list and the open dialogue refresh. */
export function useRenameSession(sessionId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (title: string) => api.renameSession(sessionId, title),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: sessionKeys.all })
      void client.invalidateQueries({ queryKey: sessionKeys.one(sessionId) })
    },
  })
}

export function useDeleteSession(sessionId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.deleteSession(sessionId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: sessionKeys.all })
    },
  })
}
