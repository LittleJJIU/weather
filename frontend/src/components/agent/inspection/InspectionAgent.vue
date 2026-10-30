<script setup lang="ts">
import { onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import AgentWorkbench from '../shared/AgentWorkbench.vue'
import { inspectionConfig } from './inspectionConfig'
import { useInspectionAgentStore } from '../../../store/agent/inspection'

const store = useInspectionAgentStore()
const { conversations, currentConversation, currentId, draft, ready, storageNotice,
  pending, requestError, userId } = storeToRefs(store)
onMounted(() => { void store.initialize() })
</script>

<template>
  <AgentWorkbench :config="inspectionConfig" :conversations="conversations"
    :conversation="currentConversation" :current-id="currentId" :draft="draft"
    :ready="ready" :storage-notice="storageNotice"
    remote :sending="pending" :send-enabled="!!userId" :error="requestError"
    placeholder="输入你的问题，与巡检辅助智能体对话…"
    @new-conversation="store.newConversation" @select="store.selectConversation"
    @rename="store.renameConversation" @delete="store.deleteConversation"
    @update:draft="store.setDraft" @send="store.sendMessage" @retry="store.retryMessage" />
</template>
