import type { AgentChatRequest, AgentChatTransport, AgentChatResponse } from '../../types/agent'

export type InspectionChatRequest = AgentChatRequest & { workspace: 'inspection' }
export interface InspectionAgentApi {
  chat: (request: InspectionChatRequest) => ReturnType<AgentChatTransport>
}
export const inspectionModelStatus = 'not-connected' as const

// EchoMind wire protocol reference; this is NOT an active endpoint.
// user_id must come from authenticated server context; never embed API keys.
export interface EchoMindChatRequest {
  message: string
  user_id: string
  conv_id: string | null
  client_request_id: string
}
export interface EchoMindChatResponse {
  conv_id: string
  response: string
  client_request_id?: string
  agent_type?: string
  intent?: string
  routing_reason?: string
  routing_confidence?: number
  tools_used?: string[]
  latency_ms?: number
}

// Future adapter field mapping: conversationId -> conv_id,
// clientRequestId -> client_request_id. Only send backendConversationId as conv_id.
// Workspace selection is a UI decision; intent/agent routing belongs to Python.
export function mapInspectionResponse(data: EchoMindChatResponse): AgentChatResponse {
  return {
    conversationId: data.conv_id, requestId: data.client_request_id,
    message: data.response, agentType: data.agent_type, intent: data.intent,
    routingReason: data.routing_reason, routingConfidence: data.routing_confidence,
    toolsUsed: data.tools_used, latencyMs: data.latency_ms,
  }
}
