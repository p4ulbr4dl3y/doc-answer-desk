import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { client, send } from './client'
import type {
  QualityTicket,
  QualityTicketPage,
  QualityTicketResolveRequest,
  TicketStatus,
  TicketTurn,
} from './types'

export function listQualityTickets(status?: TicketStatus, limit = 50): Promise<QualityTicketPage> {
  return send(
    client.GET('/v1/quality-tickets', {
      params: { query: { status: status ?? undefined, limit } },
    }),
  )
}

export function getQualityTicket(ticketId: string): Promise<QualityTicket> {
  return send(
    client.GET('/v1/quality-tickets/{ticket_id}', {
      params: { path: { ticket_id: ticketId } },
    }),
  )
}

/** The whole dialogue behind a ticket, read-only: the desk reads it, never writes into it. */
export function getQualityTicketDialogue(ticketId: string): Promise<TicketTurn[]> {
  return send(
    client.GET('/v1/quality-tickets/{ticket_id}/dialogue', {
      params: { path: { ticket_id: ticketId } },
    }),
  )
}

export function resolveQualityTicket(
  ticketId: string,
  body: QualityTicketResolveRequest,
): Promise<QualityTicket> {
  return send(
    client.POST('/v1/quality-tickets/{ticket_id}/resolve', {
      params: { path: { ticket_id: ticketId } },
      body,
    }),
  )
}

export function qualitySftExportUrl(): string {
  return '/v1/quality-tickets/export-sft'
}

export function useQualityTickets(enabled = true, status?: TicketStatus) {
  return useQuery({
    queryKey: ['quality-tickets', status ?? 'all'],
    queryFn: () => listQualityTickets(status),
    enabled,
    // The desk polls while something is waiting for a person and stops when the queue is
    // empty: the same rule the queue of jobs follows (`api/queries/jobs`). A screen that
    // asks every ten seconds whether anything happened is a screen that never sleeps.
    refetchInterval: (query) => ((query.state.data?.open_count ?? 0) > 0 ? 15_000 : false),
  })
}

/**
 * One ticket, on its own: the initiator's view of the question they asked.
 *
 * A reader who escalated a question is entitled to know what the Service did with it, and
 * the ticket carries the letter it sent — so one read answers both «что с обращением» and
 * «что ему написали». It is fetched per escalated turn and not through the desk's list:
 * the list needs `feedback:read`, and the person asking is usually not a specialist.
 */
export function useQualityTicket(ticketId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['quality-ticket', ticketId ?? ''],
    queryFn: () => getQualityTicket(ticketId ?? ''),
    enabled: enabled && Boolean(ticketId),
    // Poll while awaiting a specialist's ruling so the initiator sees the answer arrive in
    // their dialogue without reloading, and stop as soon as the ticket is resolved.
    refetchInterval: (query) => (query.state.data?.status === 'open' ? 15_000 : false),
  })
}

/**
 * The transcript a ticket came from, fetched only when the specialist unfolds it. The
 * employee's session is not opened for this: the chat there has a composer, and the desk
 * must not be able to ask in another person's name.
 */
export function useQualityTicketDialogue(ticketId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['quality-ticket-dialogue', ticketId],
    queryFn: () => getQualityTicketDialogue(ticketId),
    enabled,
  })
}

export function useResolveQualityTicket() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ ticketId, body }: { ticketId: string; body: QualityTicketResolveRequest }) =>
      resolveQualityTicket(ticketId, body),
    onSuccess: async (ticket) => {
      // The ticket that was just resolved is also the one a reader is looking at from the
      // dialogue, so its own key is refreshed with the list: otherwise the answer keeps the
      // «Ожидает ответа» it had before the Service published anything.
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['quality-tickets'] }),
        qc.invalidateQueries({ queryKey: ['quality-ticket', ticket.id] }),
        qc.invalidateQueries({ queryKey: ['documents'] }),
        qc.invalidateQueries({ queryKey: ['sources'] }),
      ])
    },
  })
}
