import { defineStore } from 'pinia'
import { createInspectionServerState } from './inspectionState'

export const useInspectionAgentStore = defineStore('agent-inspection', createInspectionServerState)
