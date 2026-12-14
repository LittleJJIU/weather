import type { SituationInput, TrafficSituation } from './trafficSituation'
import type { TrafficBrowserFrame, TrafficDiagnostic } from './trafficDiagnostic'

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

export interface AgentMediaPreview { attachment: AgentAttachment; timestamp?: number; investigationRunId?: string }

export interface AgentMessage {
  id: string
  role: MessageRole
  content: string
  createdAt: number
  type?: 'text' | 'image' | 'tool-result'
  status?: MessageStatus
  chatJob?: boolean
  reasoningMode?: 'auto' | 'fast' | 'deep'
  source?: 'traffic' | 'imported'
  clientRequestId?: string
  investigationRunId?: string
  citedFrames?: number[]
  situations?: TrafficSituation[]
  pageLinks?: string[]
  trafficDiagnostics?: TrafficDiagnostic[]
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
  serverOwned?: boolean
  localArchiveId?: string
  messageCount?: number
}

export interface AgentChatRequest {
  workspace: WorkspaceType
  conversationId?: string // Backend conversation id, NOT the local conversation id.
  conversationTitle?: string
  messageId?: string
  investigationEventId?: number
  clientRequestId: string // Retain the same value when retrying a failed request.
  message: string
  history?: { role: 'user' | 'assistant'; content: string }[]
  attachmentIds?: string[]
  situationScopes?: SituationInput[]
  diagnosticDevices?: string[]
  diagnosticBrowserFrames?: TrafficBrowserFrame[]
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
  modelInvoked?: boolean
  truncated?: boolean
  warning?: string
  evidence?: AgentEvidence[]
  situation?: TrafficSituation | null
  situations?: TrafficSituation[]
  pageLinks?: string[]
  trafficDiagnostics?: TrafficDiagnostic[]
  investigationRunId?: string
  citedFrames?: number[]
  sources?: AgentKnowledgeSource[]
  content?: string
  status?: 'success' | 'degraded' | 'failed' | 'clarification' | 'unsupported'
  error_code?: string
  diagnostics?: Record<string, unknown>
  user_message?: string | null
  retryable?: boolean
  completion_status?: 'completed' | 'partial' | 'unavailable' | 'clarification' | 'unsupported'
}

export interface AgentWorkspaceConfig {
  workspace: WorkspaceType
  label: string
  title: string
  description: string
  suggestions: readonly string[]
  attachmentLabel?: string
}
