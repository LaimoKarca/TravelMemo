import type { Event } from './travel'
import type { PhotoDTO } from './photo'
import type { TemporalEvidence } from './temporalEvidence'
import type { DraftSource } from '@/api/memoryDraft'

export interface SearchEvent extends Event {
  trip_name?: string
  has_memory_source?: boolean
}

export interface SearchRelation {
  anchor_id: string
  direction: string
  anchor_date: string
  target_date: string
}

export interface SearchItem {
  event: SearchEvent
  score: number
  reasons: string[]
  relation: SearchRelation | null
  temporal_evidence?: TemporalEvidence
}

export interface SearchPhotoItem {
  photo: PhotoDTO
  score: number
  reasons: string[]
  event?: SearchEvent | null
  trip_id?: string | null
}

export interface SearchPayload {
  query?: string
  photo_ids?: string[]
  trip_id?: string
  record_scope?: 'all' | 'standalone' | 'trip'
  date_from?: string
  date_to?: string
  city?: string
  category?: string
  limit?: number
  include_drafts?: boolean
}

export interface SearchResponse {
  items: SearchItem[]
  photo_items?: SearchPhotoItem[]
  draft_items?: DraftSource[]
  clarification: string | null
  vector_status: string
  recall_status?: 'answered' | 'insufficient_evidence' | 'needs_clarification' | 'unavailable'
  recall_summary?: string
  range_complete?: boolean
  total_matches?: number
}

export function createRecallState() {
  return {
    query: '',
    selectedTripId: '',
    selectedCity: '',
    selectedCategory: '',
    dateFrom: '',
    dateTo: '',
    searchLimit: 10,
    includeDrafts: true,
    showFilters: false,
    searchResult: null as SearchResponse | null,
    appliedSearch: null as { scope: string; limit: number } | null,
    photoResultsOpen: false,
    footprintResultsOpen: true,
    searchPhotos: [] as PhotoDTO[]
  }
}

export type RecallState = ReturnType<typeof createRecallState>
