import type { PhotoDTO } from './photo'
import type { TemporalEvidence } from './temporalEvidence'

export interface ChatDraft {
  text: string
  photos: PhotoDTO[]
  uploading: boolean
  uploadError: string
  submitting: boolean
  acceptedRequestId: string | null
}

export interface ChatWorkspaceState {
  drafts: Map<string | null, ChatDraft>
  conversations: ConversationSummary[]
}

export type MessageRole = 'user' | 'assistant'

export type MessageStatus =
  | 'answered'
  | 'insufficient_evidence'
  | 'needs_clarification'
  | 'unavailable'

export type CitationState = 'current' | 'changed' | 'deleted'

export type AnswerScope = 'memory' | 'image' | 'mixed' | 'general'
export interface TripCitation { trip_id: string; name: string; start_date: string; end_date: string; version: number; state: CitationState }
export interface ChatRequest { id: string; conversation_id: string; status: 'queued' | 'running' | 'completed' | 'failed'; message: Message | null; error: string | null }
export type RecallFeedbackAction = 'exclude_event' | 'exclude_trip' | 'restore_event' | 'restore_trip' | 'confirm_event' | 'unknown' | 'stop' | 'new'
export interface RecallFeedback {
  session_id: string
  action: RecallFeedbackAction
  subject_id?: string
}
export interface RecallCandidate {
  event_id: string
  version?: number
  trip_id: string | null
  trip_name: string | null
  place_name: string
  date: string
  time?: string | null
  exclusion_scope?: 'event' | 'trip' | null
}
export interface RecallSession {
  id: string
  status: 'active' | 'proposed' | 'confirmed' | 'unresolved'
  clarification_turns: number
  candidates: RecallCandidate[]
  reversible: RecallCandidate[]
  confirmable?: boolean
}

export interface PhotoCitation {
  photo_id: string
  version: number
  state: CitationState
  caption?: string
  thumbnail_url: string
  url: string
}

export interface Citation {
  event_id: string
  trip_id: string | null
  date: string
  place_name: string
  address?: string
  map_url?: string | null
  version: number
  state: CitationState
  temporal_evidence?: TemporalEvidence
  relation?: {
    anchor_id: string
    direction: string
    anchor_date?: string | null
    target_date?: string | null
  } | null
}

export interface Message {
  id: string
  role: MessageRole
  content: string
  status: MessageStatus
  citations: Citation[]
  created_at: string
  photos?: PhotoDTO[]
  photo_citations?: PhotoCitation[]
  answer_scope?: AnswerScope
  trip_citations?: TripCitation[]
  draft_items?: DraftSource[]
  recall_session?: RecallSession
}

export interface ConversationSummary {
  id: string
  title: string
  created_at: string
}

export interface ConversationListResponse {
  items: ConversationSummary[]
}

export interface CreateConversationPayload {
  title?: string
}

export interface MessageListResponse {
  items: Message[]
}

export interface SendMessagePayload {
  content?: string
  photo_ids?: string[]
  recall_feedback?: RecallFeedback
}

export interface UsageMeResponse {
  date: string
  requests: number
  input_tokens: number
  output_tokens: number
  daily_limit: number
  model: string
}
import type { DraftSource } from '@/api/memoryDraft'
