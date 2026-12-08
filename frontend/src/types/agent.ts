export type WorkspaceType = 'traffic' | 'inspection'
export type MessageRole = 'user' | 'assistant' | 'system'
export type MessageStatus = 'local' | 'pending' | 'completed' | 'error' | 'unknown' | 'failed'

export interface AgentAttachment {
  id: string
  name: string
  kind: 'video' | 'image' | 'text'
  size: number
  source: 'upload' | 'event'
  eventId?: number | null
  mime?: string
  metadata?: Record<string, unknown>
  available?: boolean
}

export interface AgentEvidence extends AgentAttachment {
  durationSeconds?: number | null
  frames: { index: number; timestampSeconds: number; sourceFrameIndex?: number | null }[]
  note: string
  sampleStride?: number | null
  ruleSource?: string | null
  ruleSnapshotId?: string | null
  analyzedFrameCount?: number
  windowStartSeconds?: number | null
  windowEndSeconds?: number | null
}

export interface AgentKnowledgeSource {
  document_id: string
  chunk_id: string
  title: string
  section: string
}

export interface AgentMediaPreview { attachment: AgentAttachment; timestamp?: number }

export interface AgentMessage {
  id: string
  role: MessageRole
  content: string
  createdAt: number
  type?: 'text' | 'image' | 'tool-result'
  status?: MessageStatus
  clientRequestId?: string
  metadata?: Record<string, unknown>
  error?: string
  warning?: string
  attachments?: AgentAttachment[]
  evidence?: AgentEvidence[]
  sources?: AgentKnowledgeSource[]
}

export interface AgentConversation {
  id: string
  workspace: WorkspaceType
  title: string
  messages: AgentMessage[]
  createdAt: number
  updatedAt: number
  // Local id is never replaced by the backend conversationId.
  backendConversationId?: string
  messageCount?: number
}

export interface AgentChatRequest {
  workspace: WorkspaceType
  conversationId?: string // Backend conversation id, NOT the local conversation id.
  clientRequestId: string // Retain the same value when retrying a failed request.
  message: string
  history?: { role: 'user' | 'assistant'; content: string }[]
  attachmentIds?: string[]
}

export interface AgentChatResponse {
  conversationId: string
  requestId?: string
  message: string
  agentType?: string
  intent?: string
  routingReason?: string
  routingConfidence?: number
  toolsUsed?: string[]
  latencyMs?: number
  model?: string
  truncated?: boolean
  warning?: string
  evidence?: AgentEvidence[]
  sources?: AgentKnowledgeSource[]
  content?: string
  status?: 'success' | 'degraded' | 'failed' | 'clarification' | 'unsupported'
  error_code?: string
  diagnostics?: Record<string, unknown>
  user_message?: string | null
  retryable?: boolean
  completion_status?: 'completed' | 'partial' | 'unavailable' | 'clarification' | 'unsupported'
}

export type AgentModelStatus = 'not-connected' | 'configured' | 'pending' | 'connected' | 'error'

export type AgentChatTransport = (request: AgentChatRequest) => Promise<AgentChatResponse>

export interface AgentWorkspaceConfig {
  workspace: WorkspaceType
  label: string
  title: string
  description: string
  suggestions: readonly string[]
  attachmentLabel?: string
}
