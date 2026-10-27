<script setup lang="ts">
import { onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import AgentWorkbench from '../shared/AgentWorkbench.vue'
import { trafficConfig } from './trafficConfig'
import { useTrafficAgentStore } from '../../../store/agent/traffic'

const store = useTrafficAgentStore()
const { conversations, currentConversation, currentId, draft, ready, storageNotice } = storeToRefs(store)
onMounted(() => { void store.initialize() })
</script>

<template>
  <AgentWorkbench :config="trafficConfig" :conversations="conversations"
    :conversation="currentConversation" :current-id="currentId" :draft="draft"
    :ready="ready" :storage-notice="storageNotice"
    @new-conversation="store.newConversation" @select="store.selectConversation"
    @rename="store.renameConversation" @delete="store.deleteConversation"
    @update:draft="store.setDraft" @send="store.sendLocalMessage" />
</template>
