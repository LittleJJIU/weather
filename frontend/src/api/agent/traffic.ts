import type { AgentAttachment, AgentChatRequest, AgentChatResponse } from '../../types/agent'
import request from '../../utils/request'

export type ReasoningMode = 'auto' | 'fast' | 'deep'
export type TrafficChatRequest = AgentChatRequest & { workspace: 'traffic'; reasoningMode?: ReasoningMode }

export interface TrafficAgentStatus {
  enabled: boolean
  model: string | null
  toolsEnabled: boolean
  timeoutSeconds: number
  reviewTimeoutSeconds?: number
  investigationsEnabled?: boolean
  chatJobsEnabled?: boolean
  streamEnabled?: boolean
  reasoningModes?: ReasoningMode[]
  contextWindowTokens?: number
  serverConversations?: boolean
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

export async function getTrafficAttachment(attachmentId: string, signal?: AbortSignal, investigationRunId?: string): Promise<Blob> {
  const path = investigationRunId
    ? `/api/v1/agent/workflows/runs/${encodeURIComponent(investigationRunId)}/evidence`
    : `/api/v1/agent/attachments/${encodeURIComponent(attachmentId)}/content`
  try {
    return await request.get<Blob, Blob>(path, {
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

export function getTrafficDiagnosticFrame(frameId: string, signal?: AbortSignal): Promise<Blob> {
  return request.get<Blob, Blob>(`/api/v1/agent/diagnostics/frames/${encodeURIComponent(frameId)}`, {
    signal, responseType: 'blob', timeout: 10000,
  })
}

export function chatTraffic(body: TrafficChatRequest, signal?: AbortSignal, timeoutSeconds = 300) {
  // Separate timeout for Thinking; other business requests retain their 5s limit.
  return request.post<AgentChatResponse, AgentChatResponse>(
    '/api/v1/agent/chat', body,
    { signal, timeout: (Math.min(body.attachmentIds?.length ? 900 : 300, Math.max(5, timeoutSeconds)) + 10) * 1000 },
  )
}

export function trafficErrorMessage(error: unknown): string {
  const value = (error && typeof error === 'object' ? error : {}) as {
    response?: { data?: { detail?: { message?: unknown } } }; code?: string; config?: { url?: string }
  }
  const message = value.response?.data?.detail?.message
  if (typeof message === 'string' && message.length <= 300) return message
  if (value.code === 'investigation_wait_timeout') return '复核仍在后台处理，可以重试获取结果或查看复核记录。'
  if (value.code === 'chat_job_connection') return '暂时无法查询问答进度。点击重试可以继续获取同一次结果。'
  if (value.code === 'chat_job_waiting') return '问答已提交，点击重试可以继续查看进度。'
  if (value.code === 'ECONNABORTED' || value.code === 'ETIMEDOUT') {
    const path = value.config?.url?.split('?')[0]
    if (path?.endsWith('/auth/refresh')) return 'Weather 登录续期请求超时，登录服务响应后可重试本条消息。'
    if (path?.endsWith('/auth/me')) return '检查 Weather 登录状态超时，请重新检查服务。'
    if (path?.endsWith('/agent/chat')) return '等待 Traffic 问答接口响应超时，请稍后重试。'
    return '等待 Traffic 服务响应超时，请稍后重试。'
  }
  return 'Traffic 服务暂时无法连接，请稍后重试。'
}
