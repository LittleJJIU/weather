import { defineStore } from 'pinia'
import { createConversationState } from './conversationState'

export const useInspectionAgentStore = defineStore('agent-inspection', () => createConversationState('inspection'))
