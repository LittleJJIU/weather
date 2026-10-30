import { defineStore } from 'pinia'
import { createConversationState } from './conversationState'
import { chatInspection, inspectionErrorMessage } from '../../api/agent/inspection'

export const useInspectionAgentStore = defineStore('agent-inspection', () =>
  createConversationState('inspection', { chat: chatInspection, errorMessage: inspectionErrorMessage }))
