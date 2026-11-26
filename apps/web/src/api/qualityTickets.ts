import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { client, send } from './client'
import type {
  QualityTicket,
  QualityTicketCreateRequest,
  QualityTicketPage,
  QualityTicketResolveRequest,
  TicketStatus,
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

export function createQualityTicket(body: QualityTicketCreateRequest): Promise<QualityTicket> {
  return send(client.POST('/v1/quality-tickets', { body }))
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
    refetchInterval: 10_000,
  })
}

export function useResolveQualityTicket() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ ticketId, body }: { ticketId: string; body: QualityTicketResolveRequest }) =>
      resolveQualityTicket(ticketId, body),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['quality-tickets'] }),
        qc.invalidateQueries({ queryKey: ['documents'] }),
        qc.invalidateQueries({ queryKey: ['sources'] }),
      ])
    },
  })
}
