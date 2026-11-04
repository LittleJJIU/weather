import type { AgentAttachment, AgentChatRequest, AgentChatResponse, AgentChatTransport } from '../../types/agent'
import request from '../../utils/request'

export type TrafficChatRequest = AgentChatRequest & { workspace: 'traffic' }

export interface TrafficAgentApi {
  chat: (request: TrafficChatRequest) => ReturnType<AgentChatTransport>
}

export interface TrafficAgentStatus {
  enabled: boolean
  model: string | null
  toolsEnabled: boolean
  timeoutSeconds: number
  reviewTimeoutSeconds?: number
  maxMessageChars: number
  status: 'configured' | 'disabled'
  attachments?: { maxFiles: number; maxFileBytes: number; maxVideoSeconds: number; retentionHours: number; accept: string }
}

export function uploadTrafficAttachment(file: File, signal?: AbortSignal): Promise<AgentAttachment> {
  return request.post<AgentAttachment, AgentAttachment>('/api/v1/agent/attachments', file, {
    signal, timeout: 130000,
    headers: { 'Content-Type': 'application/octet-stream', 'X-Attachment-Name': encodeURIComponent(file.name.slice(0, 120)) },
  })
}

export function getTrafficReviewDraft(eventId: string, signal?: AbortSignal): Promise<{ attachment: AgentAttachment; prompt: string }> {
  type Draft = { attachment: AgentAttachment; prompt: string }
  return request.get<Draft, Draft>(`/api/v1/agent/events/${encodeURIComponent(eventId)}/review`, { signal, timeout: 10000 })
}

export async function getTrafficAttachment(attachmentId: string, signal?: AbortSignal): Promise<Blob> {
  try {
    return await request.get<Blob, Blob>(`/api/v1/agent/attachments/${encodeURIComponent(attachmentId)}/content`, {
      responseType: 'blob', signal, timeout: 30000,
    })
  } catch (cause) {
    // Axios returns JSON errors as Blob when the successful response is binary.
    const error = cause as { response?: { data?: unknown } }
    const body = error.response?.data
    if (body instanceof Blob && body.size <= 4096) {
      try { error.response!.data = JSON.parse(await body.text()) } catch { /* Preserve the generic safe error. */ }
    }
    throw cause
  }
}

export function getTrafficAgentStatus(signal?: AbortSignal): Promise<TrafficAgentStatus> {
  return request.get<TrafficAgentStatus, TrafficAgentStatus>('/api/v1/agent/status', { signal })
}

export function chatTraffic(body: TrafficChatRequest, signal?: AbortSignal, timeoutSeconds = 300) {
  // Separate timeout for Thinking; other business requests retain their 5s limit.
  return request.post<AgentChatResponse, AgentChatResponse>(
    '/api/v1/agent/chat', body,
    { signal, timeout: (Math.min(body.attachmentIds?.length ? 900 : 300, Math.max(5, timeoutSeconds)) + 10) * 1000 },
  )
}

export function trafficErrorMessage(error: unknown): string {
  const value = (error && typeof error === 'object' ? error : {}) as { response?: { data?: { detail?: { message?: unknown } } }; code?: string }
  const message = value.response?.data?.detail?.message
  if (typeof message === 'string' && message.length <= 300) return message
  if (value.code === 'ECONNABORTED') return '等待模型响应超时，请稍后重试。'
  return 'Traffic 服务暂时无法连接，请稍后重试。'
}
