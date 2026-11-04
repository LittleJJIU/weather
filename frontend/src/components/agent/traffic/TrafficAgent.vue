<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import AgentWorkbench from '../shared/AgentWorkbench.vue'
import { trafficConfig } from './trafficConfig'
import { useTrafficAgentStore } from '../../../store/agent/traffic'
import TrafficMediaPreview from './TrafficMediaPreview.vue'
import type { AgentMediaPreview } from '../../../types/agent'

const store = useTrafficAgentStore()
const route = useRoute()
const router = useRouter()
const preview = ref<AgentMediaPreview | null>(null)
const { conversations, currentConversation, currentId, draft, ready, storageNotice,
  busy, preparing, draftAttachments, mediaAccept, error, canSend, modelStatus, connected } = storeToRefs(store)
async function importReview() {
  const eventId = route.query.reviewEvent
  if (typeof eventId !== 'string') return
  if (await store.prepareReview(eventId)) {
    const query = { ...route.query }
    delete query.reviewEvent
    await router.replace({ path: route.path, query })
  }
}
async function refresh() { await store.initialize(); await importReview() }
onMounted(refresh)
watch(() => route.query.reviewEvent, () => { if (ready.value) void importReview() })
watch(() => store.userId, () => { preview.value = null })
</script>

<template>
  <div class="traffic-agent-page">
  <AgentWorkbench :config="trafficConfig" :conversations="conversations"
    :conversation="currentConversation" :current-id="currentId" :draft="draft"
    :ready="ready" :storage-notice="storageNotice"
    remote :sending="busy" :send-enabled="canSend" :model-status="modelStatus" :connected="connected" :error="error" refresh-enabled
    :attachments="draftAttachments" attachments-enabled :attachment-accept="mediaAccept" :uploading="preparing"
    @upload="store.uploadFiles" @remove-attachment="store.removeAttachment" @preview="preview = $event"
    placeholder="输入交通问题，查询或分析业务数据…"
    @new-conversation="store.newConversation" @select="store.selectConversation"
    @rename="store.renameConversation" @delete="store.deleteConversation"
    @update:draft="store.setDraft" @send="store.sendMessage" @retry="store.retryMessage" @refresh="refresh" />
  <TrafficMediaPreview v-if="preview" :selection="preview" @close="preview = null" />
  </div>
</template>

<style scoped>
.traffic-agent-page { display: flex; flex: 1; min-width: 0; min-height: 0; width: 100%; height: 100%; }
.traffic-agent-page > .agent-workbench { flex: 1; min-width: 0; }
</style>
