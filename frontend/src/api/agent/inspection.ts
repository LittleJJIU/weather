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
  completion_status?: 'completed' | 'partial' | 'unavailable' | 'clarification' | 'unsupported'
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
  if (data.completion_status !== undefined && !['completed', 'partial', 'unavailable', 'clarification', 'unsupported'].includes(data.completion_status))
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
  const failure = error as { response?: { status?: number; data?: { detail?: { code?: unknown; retryable?: unknown } } }; code?: string }
  const status = failure.response?.status, detail = failure.response?.data?.detail
  const code = typeof detail?.code === 'string' ? detail.code : ''
  if (status === 401) return '登录已失效，请重新登录。'
  if (code === 'attachment_format') return '文件格式不受支持，请更换后重试。'
  if (code === 'attachment_quota') return '文件过大、数量过多或存储空间不足，请调整附件后重试。'
  if (code === 'attachment_timeout') return '文件上传超时，请重新上传。'
  if (code === 'attachment_unavailable') return '文件已删除、过期或不可用，请重新上传。'
  if (code === 'attachment_invalid' || code === 'attachment_filename') return '无法处理该文件，请检查文件名、格式和内容。'
  if (code === 'attachment_scope') return '当前会话无权使用该文件，请重新上传。'
  if (status === 403) return '当前账号没有执行此操作的权限。'
  if (status === 404) return '会话或文件不存在，可能已被删除。'
  if (status === 409) return code === 'conversation_busy'
    ? '该会话正在处理另一条请求，请稍后恢复结果。' : '当前状态已发生变化，请刷新后重试。'
  if (status === 413) return '文件过大，请选择更小的文件。'
  if (status === 415) return '文件格式不受支持，请更换后重试。'
  if (status === 422) return '提交内容不符合要求，请检查消息、附件或查询条件。'
  if (failure.code === 'ECONNABORTED') return '请求等待超时，结果尚未确认，请恢复回答。'
  if (!status || status === 408 || status === 429) return '暂未确认请求结果，请稍后恢复回答。'
  if (status >= 500 && detail?.retryable === true) return '服务暂时不可用，可稍后重试。'
  if (status >= 500) return '服务暂时不可用，请稍后重试。'
  return '请求未能完成，请检查网络后重试。'
}
