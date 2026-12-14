import type { AgentAttachment, AgentChatResponse, AgentConversation, AgentMessage } from '../../types/agent'
import { readTrafficDiagnostics } from '../../types/trafficDiagnostic'
import { readTrafficSituations } from '../../types/trafficSituation'
import request from '../../utils/request'

const base = '/api/v1/agent/conversations'
const path = (id: string) => `${base}/${encodeURIComponent(id)}`
export const trafficConversationPage = 30

type Summary = Pick<AgentConversation, 'id' | 'title' | 'createdAt' | 'updatedAt'>
interface SavedTurn {
  id: string
  role: 'user' | 'assistant'
  content: string
  source: 'traffic' | 'imported'
  status: 'pending' | 'completed' | 'error'
  createdAt: number
  updatedAt?: number
  requestId?: string
  investigationRunId?: string
  attachments?: AgentAttachment[]
  result?: AgentChatResponse
  error?: string
}
interface ConversationDetail extends Summary {
  turns: SavedTurn[]
  nextBefore?: number
}

export const listTrafficConversations = (offset = 0) =>
  request.get<Summary[], Summary[]>(base, { params: { offset, limit: trafficConversationPage } })
export const loadTrafficConversation = (id: string, before?: number) =>
  request.get<ConversationDetail, ConversationDetail>(path(id), { params: { before, limit: trafficConversationPage } })
export const renameTrafficConversation = (id: string, title: string) =>
  request.patch<Summary, Summary>(path(id), { title })
export const removeTrafficConversation = (id: string) => request.delete(path(id))

export function importTrafficConversation(conversation: AgentConversation) {
  const messages = conversation.messages.flatMap(item =>
    (item.role === 'user' || item.role === 'assistant') && item.content.trim()
      ? [{ id: item.id, role: item.role, content: item.content, createdAt: item.createdAt }] : [])
  return request.post<Summary, Summary>(`${base}/import`, {
    id: conversation.id, title: conversation.title, createdAt: conversation.createdAt, messages,
  })
}

export function trafficAssistantMessage(userMessageId: string, result: AgentChatResponse, createdAt: number,
  run?: { id: string; citedFrames: number[] }): AgentMessage {
  return {
    id: `${userMessageId}-reply`, role: 'assistant', type: 'text', content: result.message,
    createdAt, status: 'completed',
    warning: result.warning || (result.truncated ? '回答达到输出上限，内容可能不完整。' : undefined),
    metadata: { model: result.model, toolsUsed: result.toolsUsed, latencyMs: result.latencyMs },
    investigationRunId: run?.id ?? result.investigationRunId ?? undefined,
    citedFrames: run?.citedFrames ?? result.citedFrames,
    situations: readTrafficSituations(result.situations, result.situation),
    pageLinks: result.pageLinks,
    trafficDiagnostics: readTrafficDiagnostics(result.trafficDiagnostics),
    evidence: result.evidence,
  }
}

export function savedTrafficMessages(turns: SavedTurn[]): AgentMessage[] {
  return turns.flatMap(turn => {
    const message: AgentMessage = {
      id: turn.id, role: turn.role, type: 'text', content: turn.content, source: turn.source,
      status: turn.status, createdAt: turn.createdAt, clientRequestId: turn.requestId ?? undefined,
      investigationRunId: turn.investigationRunId ?? undefined,
      chatJob: turn.status === 'pending', attachments: turn.attachments, error: turn.error ?? undefined,
    }
    return turn.result ? [message, trafficAssistantMessage(turn.id, turn.result, turn.updatedAt ?? turn.createdAt)] : [message]
  })
}
