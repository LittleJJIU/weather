import { defineStore } from 'pinia'
import { createConversationState } from './conversationState'

export const useTrafficAgentStore = defineStore('agent-traffic', () => createConversationState('traffic'))
