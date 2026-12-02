import request from '../../utils/request'
import type { AgentChatRequest, AgentChatResponse, AgentKnowledgeSource, AgentAttachment } from '../../types/agent'

export type InspectionChatRequest = AgentChatRequest & { workspace: 'inspection' }

export interface InspectionConversation {
  id: string; title: string; createdAt: string; updatedAt: string; messageCount: number
}
export interface InspectionMessage {
  id: number; sequence: number; role: 'user' | 'assistant'; content: string
  createdAt: string; clientRequestId: string; sources: AgentKnowledgeSource[]
  attachments?: AgentAttachment[]
  status?: 'success' | 'degraded' | 'failed' | 'clarification' | 'unsupported'; error_code?: string
  user_message?: string | null; retryable?: boolean
}
export interface InspectionDetail extends InspectionConversation {
  messages: InspectionMessage[]; hasMore: boolean; nextBeforeSequence: number | null
}
const root = '/api/v1/agent/inspection/conversations'
export const listInspectionConversations = (offset = 0, signal?: AbortSignal) =>
  request.get<unknown, { items: InspectionConversation[]; total: number; hasMore: boolean; limit: number; offset: number }>(
    root, { params: { offset, limit: 20 }, signal })
export const createInspectionConversation = (title = '新会话', signal?: AbortSignal) =>
  request.post<unknown, InspectionConversation>(root, { title }, { signal })
export const getInspectionConversation = (id: string, beforeSequence?: number, signal?: AbortSignal) =>
  request.get<unknown, InspectionDetail>(root + '/' + encodeURIComponent(id), {
    params: { limit: 50, ...(beforeSequence ? { beforeSequence } : {}) }, signal })
export const renameInspectionConversation = (id: string, title: string, signal?: AbortSignal) =>
  request.patch<unknown, InspectionConversation>(root + '/' + encodeURIComponent(id), { title }, { signal })
export const deleteInspectionConversation = (id: string, signal?: AbortSignal) =>
  request.delete(root + '/' + encodeURIComponent(id), { signal })

export async function chatInspection(body: AgentChatRequest, signal?: AbortSignal): Promise<AgentChatResponse> {
  // Only the Weather API is browser-visible. Credentials and model selection
  // belong to its server-side adapter, never to VITE_ settings or localStorage.
  const data = await request.post<unknown, AgentChatResponse>('/api/v1/agent/inspection/chat', {
    message: body.message,
    conversationId: body.conversationId,
    clientRequestId: body.clientRequestId,
    ...(body.attachmentIds?.length ? { attachmentIds: [...new Set(body.attachmentIds)].sort() } : {}),
  }, { timeout: 120000, signal })
  if (!data || typeof data.message !== 'string' || !data.message.trim() ||
      typeof data.conversationId !== 'string' || !data.conversationId ||
      data.requestId !== body.clientRequestId || typeof data.model !== 'string') {
    throw new Error('巡检模型返回无效响应，请重试。')
  }
  if (data.content !== undefined && data.content !== data.message) throw new Error('巡检模型返回无效响应，请重试。')
  if (data.status !== undefined && !['success', 'degraded', 'failed', 'clarification', 'unsupported'].includes(data.status))
    throw new Error('巡检模型返回无效响应，请重试。')
  if (data.retryable !== undefined && typeof data.retryable !== 'boolean')
    throw new Error('巡检模型返回无效响应，请重试。')
  const sources = normalizeSources(data.sources)
  if (sources === null) throw new Error('巡检模型返回无效响应，请重试。')
  data.sources = sources
  return data
}

const attachmentRoot = '/api/v1/agent/inspection/attachments'
export const uploadInspectionAttachment = (file: File, conversationId: string, signal?: AbortSignal) => {
  return request.post<unknown, AgentAttachment>(attachmentRoot, file, { signal, timeout: 120000,
    params: { conversationId }, headers: { 'Content-Type': 'application/octet-stream', 'X-File-Name': encodeURIComponent(file.name) } })
}
export const listInspectionAttachments = (conversationId: string, signal?: AbortSignal) =>
  request.get<unknown, { items: AgentAttachment[] }>(attachmentRoot, { params: { conversationId }, signal })
export const deleteInspectionAttachment = (id: string, signal?: AbortSignal) =>
  request.delete(attachmentRoot + '/' + encodeURIComponent(id), { signal })
export const getInspectionAttachment = (id: string, signal?: AbortSignal) =>
  request.get<unknown, Blob>(attachmentRoot + '/' + encodeURIComponent(id) + '/content', { signal, responseType: 'blob' })
export const previewInspectionAttachment = (id: string, signal?: AbortSignal) =>
  request.get<unknown, { attachment: AgentAttachment; chunks: { index: number; text: string }[] }>(
    attachmentRoot + '/' + encodeURIComponent(id) + '/preview', { signal })
export const prepareInspectionAlarm = (resultId: string, clientRequestId: string) =>
  request.post<unknown, { status: string; confirmationToken?: string; message?: string; clientRequestId?: string }>(
    '/api/v1/agent/inspection/perception-results/' + encodeURIComponent(resultId) + '/alarm/prepare', { clientRequestId })
export const confirmInspectionAlarm = (resultId: string, clientRequestId: string, confirmationToken: string) =>
  request.post('/api/v1/agent/inspection/perception-results/' + encodeURIComponent(resultId) + '/alarm/confirm',
    { clientRequestId, confirmationToken, confirmed: true })

function normalizeSources(value: unknown): AgentKnowledgeSource[] | null {
  if (value === undefined) return [] // Compatible with servers before sources.
  if (!Array.isArray(value) || value.length > 5) return null
  const result: AgentKnowledgeSource[] = []
  for (const item of value) {
    if (!item || typeof item !== 'object') return null
    const source = item as Record<string, unknown>
    const documentId = source.document_id ?? source.documentId
    const chunkId = source.chunk_id ?? source.chunkId
    if (typeof documentId !== 'string' || !documentId || typeof chunkId !== 'string' || !chunkId ||
        typeof source.title !== 'string' || !source.title || typeof source.section !== 'string') return null
    result.push({ document_id: documentId, chunk_id: chunkId,
      title: source.title, section: source.section })
  }
  return result
}

export function inspectionErrorMessage(error: unknown): string {
  const failure = error as { response?: { status?: number; data?: { detail?: { message?: unknown; user_message?: unknown } } }; code?: string }
  if (failure.response?.status === 401) return '登录已失效，请重新登录。'
  const detail = failure.response?.data?.detail
  const safeText = (value: string) => value.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/[*_`#>]/g, '').replace(/\s+/g, ' ').trim().slice(0, 300)
  if (typeof detail?.user_message === 'string' && detail.user_message.trim()) return safeText(detail.user_message)
  if (typeof detail?.message === 'string') return safeText(detail.message)
  if (failure.response?.status === 404) return '会话不存在、已删除或不可访问，请选择其他会话。'
  if (failure.response?.status === 409) return '会话正在处理请求，请稍后恢复结果。'
  if (failure.response?.status === 422) return '消息或上下文超出限制，请缩短问题或新建对话。'
  if (failure.response?.status === 503) return '巡检服务暂不可用，请稍后恢复请求结果。'
  if (failure.code === 'ECONNABORTED') return '请求超时，结果尚未确认，请使用原请求恢复结果。'
  return '网络请求未完成，结果尚未确认，请恢复请求结果。'
}
