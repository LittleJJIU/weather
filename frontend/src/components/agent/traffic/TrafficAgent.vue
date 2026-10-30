<script setup lang="ts">
import { onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import AgentWorkbench from '../shared/AgentWorkbench.vue'
import { trafficConfig } from './trafficConfig'
import { useTrafficAgentStore } from '../../../store/agent/traffic'

const store = useTrafficAgentStore()
const { conversations, currentConversation, currentId, draft, ready, storageNotice,
  busy, error, canSend, modelStatus, connected } = storeToRefs(store)
onMounted(() => { void store.initialize() })
</script>

<template>
  <AgentWorkbench :config="trafficConfig" :conversations="conversations"
    :conversation="currentConversation" :current-id="currentId" :draft="draft"
    :ready="ready" :storage-notice="storageNotice"
    remote :sending="busy" :send-enabled="canSend" :model-status="modelStatus" :connected="connected" :error="error" refresh-enabled
    placeholder="输入交通问题，查询或分析业务数据…"
    @new-conversation="store.newConversation" @select="store.selectConversation"
    @rename="store.renameConversation" @delete="store.deleteConversation"
    @update:draft="store.setDraft" @send="store.sendMessage" @retry="store.retryMessage" @refresh="store.initialize" />
</template>
