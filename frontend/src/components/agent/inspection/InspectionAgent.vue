<script setup lang="ts">
import { onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import AgentWorkbench from '../shared/AgentWorkbench.vue'
import { inspectionConfig } from './inspectionConfig'
import { useInspectionAgentStore } from '../../../store/agent/inspection'

const store = useInspectionAgentStore()
const { conversations, currentConversation, currentId, draft, ready, storageNotice,
  pending, requestError, retryMessageId, modelStatus } = storeToRefs(store)
onMounted(() => { void store.initialize() })
</script>

<template>
  <AgentWorkbench :config="inspectionConfig" :conversations="conversations"
    :conversation="currentConversation" :current-id="currentId" :draft="draft"
    :ready="ready" :storage-notice="storageNotice"
    :pending="pending" :request-error="requestError" :retry-message-id="retryMessageId" :model-status="modelStatus"
    @new-conversation="store.newConversation" @select="store.selectConversation"
    @rename="store.renameConversation" @delete="store.deleteConversation"
    @update:draft="store.setDraft" @send="store.sendMessage" @retry="store.retryMessage" />
</template>
