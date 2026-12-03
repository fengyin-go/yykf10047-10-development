import { request } from './client'
import type { Decision, Delegation, Enablement, SigningResponse, WorkItem } from '@/data/signing'

async function post<T>(path: string, body: unknown): Promise<SigningResponse<T>> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as SigningResponse<T>
}

async function get<T>(path: string): Promise<SigningResponse<T>> {
  const response = await request(path)
  return (await response.json()) as SigningResponse<T>
}

export function createDelegation(values: Record<string, unknown>) {
  return post<{ delegation: Delegation }>('/api/signing/delegations', values)
}

export function listDelegations(project?: number) {
  const query = project ? `?project=${project}` : ''
  return get<{ items: Delegation[]; total: number }>(`/api/signing/delegations${query}`)
}

export function revokeDelegation(id: number, effectiveAt?: string) {
  return post<{ delegation: Delegation }>(`/api/signing/delegations/${id}/revoke`, {
    生效时点: effectiveAt ?? undefined,
  })
}

export function acceptWorkItem(values: Record<string, unknown>) {
  return post<{ work_item: WorkItem }>('/api/signing/work-items', values)
}

export function listWorkItems(project?: number) {
  const query = project ? `?project=${project}` : ''
  return get<{ items: WorkItem[]; total: number }>(`/api/signing/work-items${query}`)
}

export function approveWorkItem(id: number, values: Record<string, unknown>) {
  return post<{
    decision: Decision
    work_item: WorkItem
    replayed: boolean
    enablement?: Record<string, unknown>
  }>(`/api/signing/work-items/${id}/approve`, values)
}

export function checkQualification(values: Record<string, unknown>) {
  return post<{
    qualification: {
      qualified: boolean
      可启用: boolean
      basis: Record<string, string> | null
    }
  }>('/api/signing/qualification', values)
}

export function fetchEnablement(project: number, protocolId?: number) {
  const query = protocolId ? `?protocolId=${protocolId}` : ''
  return get<{ enablement: Enablement }>(
    `/api/signing/projects/${project}/enablement${query}`,
  )
}
