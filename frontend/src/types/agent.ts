export type WorkspaceType = 'traffic' | 'inspection'
export type MessageRole = 'user' | 'assistant' | 'system'
export type MessageStatus = 'local' | 'pending' | 'completed' | 'error'

export interface AgentMessage {
  id: string
  role: MessageRole
  content: string
  createdAt: number
  type?: 'text' | 'image' | 'tool-result'
  status?: MessageStatus
  clientRequestId?: string
  metadata?: Record<string, unknown>
}

export interface AgentConversation {
  id: string
  workspace: WorkspaceType
  title: string
  messages: AgentMessage[]
  createdAt: number
  updatedAt: number
  // Local id is never replaced by the Python service's conv_id.
  backendConversationId?: string
}

export interface AgentChatRequest {
  workspace: WorkspaceType
  conversationId?: string // Backend conversation id, NOT the local conversation id.
  clientRequestId: string // Retain the same value when retrying a future request.
  message: string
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
}

export type AgentChatTransport = (request: AgentChatRequest) => Promise<AgentChatResponse>

export interface AgentWorkspaceConfig {
  workspace: WorkspaceType
  label: string
  title: string
  description: string
  suggestions: readonly string[]
  attachmentLabel?: string
}
