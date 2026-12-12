import { request } from './auth'
import type { Event } from '@/types/travel'

export interface MemoryFields {
  place_name: string | null
  city: string
  address: string
  category: string
  date: string | null
  time: string | null
  timezone: string
  notes: string
}
export interface MemoryDraft {
  id: string
  version: number
  status: 'editing' | 'transcribing' | 'organizing' | 'ready' | 'failed' | 'committed'
  original_text: string
  text: string
  fields: MemoryFields
  suggested: MemoryFields | null
  created_at: string
  updated_at: string
  error?: string | null
  interrupted?: boolean
  can_retry_audio?: boolean
  committed_event_id?: string | null
}
export interface DraftSource {
  id: string
  source: 'quick_memory' | 'trip_draft'
  version: number
  trip_id?: string | null
  date?: string | null
  text?: string | null
  state: 'current' | 'changed' | 'deleted'
}
export interface MemoryEventSource {
  draft_id: string
  source: 'text' | 'audio'
  original_text: string
  corrected_text: string
}
interface DraftMutation { version: number; request_id: string }
export interface DraftDestination { trip_id: string; trip_version: number; before_event_id?: string | null }

const base = '/memory-drafts'
const path = (id: string) => `${base}/${encodeURIComponent(id)}`
const post = <T>(url: string, body: unknown) =>
  request<T>(url, { method: 'POST', body: JSON.stringify(body) })

export const listMemoryDrafts = (offset = 0) => request<{ items: MemoryDraft[]; next_offset?: number | null }>(offset ? `${base}?offset=${offset}` : base)
export const getMemoryDraft = (id: string) => request<MemoryDraft>(path(id))
export const getMemoryEventSource = (id: string) => request<MemoryEventSource | null>(`${base}/event-source/${encodeURIComponent(id)}`)
export const createMemoryDraft = (text: string, request_id: string) => post<MemoryDraft>(base, { text, request_id, auto_organize: true })
export const patchMemoryDraft = (id: string, changes: { version: number; text?: string; fields?: MemoryFields }) =>
  request<MemoryDraft>(path(id), { method: 'PATCH', body: JSON.stringify(changes) })
export const organizeMemoryDraft = (id: string, body: DraftMutation) => post<MemoryDraft>(`${path(id)}/organize`, { ...body, auto_apply: true })
export const retryMemoryAudio = (id: string, body: DraftMutation) => post<MemoryDraft>(`${path(id)}/retry-audio`, body)
export const linkMemoryDraftToTrip = (id: string, body: { version: number; trip_id: string; trip_draft_id: string }) =>
  post<MemoryDraft>(`${path(id)}/link-trip`, body)
export const commitMemoryDraft = (id: string, body: DraftMutation & Partial<DraftDestination>) =>
  post<{ draft: MemoryDraft; event: Event }>(`${path(id)}/commit`, body)
export const deleteMemoryDraft = (id: string, version: number) =>
  request<void>(`${path(id)}?version=${version}`, { method: 'DELETE' })

export function uploadMemoryAudio(audio: Blob, requestId: string, transcribeOnly = false, interrupted = false) {
  const query = new URLSearchParams({ request_id: requestId, transcribe_only: String(transcribeOnly), auto_organize: String(!transcribeOnly), interrupted: String(interrupted) })
  return request<MemoryDraft>(`${base}/audio?${query}`, { method: 'POST', body: audio })
}
