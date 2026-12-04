import { request } from './auth'
import type { ChatRequest } from '../types/conversation'

export function enqueueMessage(conversationId: string, requestId: string, payload: SendMessagePayload): Promise<ChatRequest> {
  return request(`/conversations/${encodeURIComponent(conversationId)}/requests`, { method: 'POST', body: JSON.stringify({ ...payload, request_id: requestId }) })
}
export function getChatRequest(conversationId: string, requestId: string): Promise<ChatRequest> {
  return request(`/conversations/${encodeURIComponent(conversationId)}/requests/${encodeURIComponent(requestId)}`)
}
export function listChatRequests(conversationId: string): Promise<{ items: ChatRequest[] }> {
  return request(`/conversations/${encodeURIComponent(conversationId)}/requests`)
}
import type {
  ConversationListResponse,
  ConversationSummary,
  CreateConversationPayload,
  Message,
  MessageListResponse,
  SendMessagePayload,
  UsageMeResponse
} from '../types/conversation'

export async function listConversations(): Promise<ConversationListResponse> {
  return request<ConversationListResponse>('/conversations', {
    method: 'GET'
  })
}

export async function createConversation(payload: CreateConversationPayload = {}): Promise<ConversationSummary> {
  const body: Record<string, any> = {}
  if (payload.title && payload.title.trim()) {
    body.title = payload.title.trim()
  }
  return request<ConversationSummary>('/conversations', {
    method: 'POST',
    body: JSON.stringify(body)
  })
}

export async function deleteConversation(id: string): Promise<void> {
  return request<void>(`/conversations/${encodeURIComponent(id)}`, {
    method: 'DELETE'
  })
}

export async function listMessages(conversationId: string): Promise<MessageListResponse> {
  return request<MessageListResponse>(`/conversations/${encodeURIComponent(conversationId)}/messages`, {
    method: 'GET'
  })
}

export async function sendMessage(conversationId: string, payload: SendMessagePayload): Promise<Message> {
  const body: Record<string, any> = {
    content: payload.content ?? ''
  }
  if (payload.photo_ids && payload.photo_ids.length > 0) {
    body.photo_ids = payload.photo_ids
  }
  if (payload.recall_feedback) body.recall_feedback = payload.recall_feedback
  return request<Message>(`/conversations/${encodeURIComponent(conversationId)}/messages`, {
    method: 'POST',
    body: JSON.stringify(body)
  })
}

export async function getUsage(): Promise<UsageMeResponse> {
  return request<UsageMeResponse>('/usage/me', {
    method: 'GET'
  })
}
