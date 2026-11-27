import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import * as api from '@/api/client'
import { accessKeys } from '@/api/keys'
import type { CreateKeyRequest, UpdateKeyRequest } from '@/api/types'

// --- access -----------------------------------------------------------------
//
// Every key mutation invalidates the list: a rename shows up in it at once, and an
// administrator who renames twice should never see the first name in the second place. The
// secret itself is not cached anywhere - it exists in the mutation result and dies with the
// component that showed it.

export function useKeys(enabled = true) {
  return useQuery({
    queryKey: accessKeys.all,
    queryFn: api.listKeys,
    enabled,
  })
}

function useInvalidateAccess() {
  const client = useQueryClient()
  return () => {
    void client.invalidateQueries({ queryKey: accessKeys.all })
  }
}

export function useCreateKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (body: CreateKeyRequest) => api.createKey(body),
    onSuccess: invalidate,
  })
}

export function useUpdateKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (input: { keyId: string; body: UpdateKeyRequest }) =>
      api.updateKey(input.keyId, input.body),
    onSuccess: invalidate,
  })
}

export function useRotateKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (keyId: string) => api.rotateKey(keyId),
    onSuccess: invalidate,
  })
}

export function useRevokeKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (keyId: string) => api.revokeKey(keyId),
    onSuccess: invalidate,
  })
}
