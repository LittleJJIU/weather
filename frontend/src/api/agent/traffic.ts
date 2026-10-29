import type { AgentChatRequest, AgentChatResponse, AgentChatTransport } from '../../types/agent'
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
  maxMessageChars: number
  status: 'configured' | 'disabled'
}

export function getTrafficAgentStatus(signal?: AbortSignal): Promise<TrafficAgentStatus> {
  return request.get<TrafficAgentStatus, TrafficAgentStatus>('/api/v1/agent/status', { signal })
}

export function chatTraffic(body: TrafficChatRequest, signal?: AbortSignal, timeoutSeconds = 300) {
  // Separate timeout for Thinking; other business requests retain their 5s limit.
  return request.post<AgentChatResponse, AgentChatResponse>(
    '/api/v1/agent/chat', body,
    { signal, timeout: (Math.min(300, Math.max(5, timeoutSeconds)) + 10) * 1000 },
  )
}

export function trafficErrorMessage(error: unknown): string {
  const value = (error && typeof error === 'object' ? error : {}) as { response?: { data?: { detail?: { message?: unknown } } }; code?: string }
  const message = value.response?.data?.detail?.message
  if (typeof message === 'string' && message.length <= 300) return message
  if (value.code === 'ECONNABORTED') return '等待模型响应超时，请稍后重试。'
  return 'Traffic 服务暂时无法连接，请稍后重试。'
}
