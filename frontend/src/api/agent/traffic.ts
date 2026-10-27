import type { AgentChatRequest, AgentChatTransport } from '../../types/agent'

export type TrafficChatRequest = AgentChatRequest & { workspace: 'traffic' }

// Integration seam only. A future traffic service adapter implements this
// contract using its own configured service URL/proxy and server-side secrets.
// There is deliberately no HTTP request or pretend successful response here.
export interface TrafficAgentApi {
  chat: (request: TrafficChatRequest) => ReturnType<AgentChatTransport>
}
export const trafficModelStatus = 'not-connected' as const
