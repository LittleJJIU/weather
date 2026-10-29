import request from '../../utils/request'
import type { AgentChatRequest, AgentChatResponse } from '../../types/agent'

export type InspectionChatRequest = AgentChatRequest & { workspace: 'inspection' }

export async function chatInspection(body: AgentChatRequest): Promise<AgentChatResponse> {
  // Only the Weather API is browser-visible. Credentials and model selection
  // belong to its server-side adapter, never to VITE_ settings or localStorage.
  const data = await request.post<unknown, AgentChatResponse>('/api/v1/agent/inspection/chat', {
    message: body.message,
    history: body.history ?? [],
    conversationId: body.conversationId,
    clientRequestId: body.clientRequestId,
  }, { timeout: 120000 })
  if (!data || typeof data.message !== 'string' || !data.message.trim() ||
      typeof data.conversationId !== 'string' || !data.conversationId ||
      data.requestId !== body.clientRequestId || typeof data.model !== 'string') {
    throw new Error('巡检模型返回无效响应，请重试。')
  }
  return data
}

export function inspectionErrorMessage(error: unknown): string {
  const failure = error as { response?: { status?: number; data?: { detail?: { message?: unknown } } }; code?: string }
  if (failure.response?.status === 401) return '登录已失效，请重新登录。'
  const detail = failure.response?.data?.detail
  if (typeof detail?.message === 'string') return detail.message
  if (failure.response?.status === 422) return '消息或上下文超出限制，请缩短问题或新建对话。'
  if (failure.code === 'ECONNABORTED') return '巡检模型响应超时，请稍后重试。'
  return '巡检模型请求失败，请检查网络或模型服务后重试。'
}
