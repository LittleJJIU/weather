<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { pageLinks } from '../../../navigation'
import { storeToRefs } from 'pinia'
import AgentWorkbench from '../shared/AgentWorkbench.vue'
import { trafficConfig } from './trafficConfig'
import { useTrafficAgentStore } from '../../../store/agent/traffic'
import TrafficMediaPreview from './TrafficMediaPreview.vue'
import TrafficInvestigation from './TrafficInvestigation.vue'
import TrafficLiveAnswer from './TrafficLiveAnswer.vue'
import TrafficSituationCard from './TrafficSituationCard.vue'
import TrafficDiagnosticCard from './TrafficDiagnosticCard.vue'
import type { AgentMediaPreview } from '../../../types/agent'

const store = useTrafficAgentStore()
const route = useRoute()
const router = useRouter()
const preview = ref<AgentMediaPreview | null>(null)
const { live, reasoningMode, modeEnabled, conversations, currentConversation, currentId, draft, ready, storageNotice,
  busy, preparing, draftAttachments, mediaAccept, error, canSend, modelStatus, connected,
  investigationsEnabled, canInvestigate, serverMode, hasMoreConversations, hasMoreMessages,
  loadingHistory, loadingList, hasLocalHistory, importing } = storeToRefs(store)
const reviewEvent = computed(() => {
  const id = route.query.reviewEvent ?? route.query.investigateEvent
  return typeof id === 'string' ? id : undefined
})
const investigationId = computed(() => typeof route.query.run === 'string' && /^[a-f0-9]{32}$/.test(route.query.run)
  ? route.query.run : undefined)
const showInvestigations = computed(() => store.userId && route.query.investigations === '1' && !reviewEvent.value)

function openInvestigations() {
  preview.value = null
  void router.push({ path: route.path, query: { investigations: '1' } })
}
function selectInvestigation(id: string) {
  preview.value = null
  void router.push({ path: route.path, query: { investigations: '1', run: id } })
}
function closeInvestigations() {
  preview.value = null
  void router.push({ path: route.path })
}

function reviewAgain(eventId: number) {
  preview.value = null
  void router.push({ path: route.path, query: { reviewEvent: String(eventId) } })
}

async function importReview() {
  const eventId = reviewEvent.value
  if (!eventId || !await store.prepareReview(eventId) || reviewEvent.value !== eventId) return
  const query = { ...route.query }
  delete query.reviewEvent
  delete query.investigateEvent
  delete query.investigations
  delete query.run
  await router.replace({ path: route.path, query })
}
async function refresh() { await store.initialize(); await importReview() }
onMounted(refresh)
watch(reviewEvent, () => { if (ready.value) void importReview() })
watch(() => store.userId, () => { preview.value = null })
</script>

<template>
  <div class="traffic-agent-page">
  <TrafficInvestigation v-if="showInvestigations" :key="store.userId || ''" :run-id="investigationId"
    :can-review="canInvestigate && !busy && !preparing" @select="selectInvestigation" @close="closeInvestigations"
    @review-again="reviewAgain" @preview="preview = $event" />
  <AgentWorkbench v-else :config="trafficConfig" :conversations="conversations"
    :conversation="currentConversation" :current-id="currentId" :draft="draft"
    :ready="ready" :storage-notice="storageNotice"
    remote :sending="busy" :send-enabled="canSend" :model-status="modelStatus" :connected="connected" :error="error" refresh-enabled
    :server-history="serverMode" :has-more-conversations="hasMoreConversations" :has-more-messages="hasMoreMessages"
    :loading-list="loadingList" :loading-history="loadingHistory"
    :attachments="draftAttachments" attachments-enabled :attachment-accept="mediaAccept" :uploading="preparing"
    @upload="store.uploadFiles" @remove-attachment="store.removeAttachment" @preview="preview = $event"
    placeholder="输入交通问题，查询或分析业务数据…"
    @new-conversation="store.newConversation" @select="store.selectConversation"
    @rename="store.renameConversation" @delete="store.deleteConversation"
    @load-more="store.loadMoreConversations" @load-older="store.loadOlderMessages"
    @update:draft="store.setDraft" @send="store.sendMessage" @retry="store.retryMessage" @refresh="refresh">
    <template #live-answer>
      <TrafficLiveAnswer v-if="busy && live && currentId === live.conversationId" :steps="live.steps" :text="live.text" />
    </template>
    <template #header-actions>
      <span v-if="modeEnabled && draftAttachments.length" class="evidence-mode">附件分析</span>
      <select v-else-if="modeEnabled" v-model="reasoningMode" class="investigations-link reasoning"
        aria-label="推理模式" :disabled="busy || preparing" title="自动模式按任务需要调整推理深度">
        <option value="auto">自动</option>
        <option value="fast">快速</option>
        <option value="deep">深度</option>
      </select>
      <button v-if="serverMode && hasLocalHistory" type="button" class="investigations-link"
        :disabled="importing || busy" @click="store.importLocalHistory()">
        {{ importing ? '正在导入…' : '导入本地聊天' }}
      </button>
      <button v-if="investigationsEnabled" type="button" class="investigations-link" @click="openInvestigations()">
        复核记录
      </button>
    </template>
    <template #message-result="{ message }">
      <RouterLink v-for="link in pageLinks(message.pageLinks)" :key="link.label"
        class="page-link" :to="link.path">打开{{ link.label }} <span aria-hidden="true">→</span></RouterLink>
      <TrafficSituationCard v-for="(situation, index) in message.situations" :key="index"
        :situation="situation" @review="reviewAgain" />
      <TrafficDiagnosticCard v-for="(report, index) in message.trafficDiagnostics" :key="`diag-${index}`" :report="report" />
    </template>
  </AgentWorkbench>
  <TrafficMediaPreview v-if="preview" :selection="preview" @close="preview = null" />
  </div>
</template>

<style scoped>
.traffic-agent-page { display: flex; flex: 1; min-width: 0; min-height: 0; width: 100%; height: 100%; }
.traffic-agent-page > .agent-workbench { flex: 1; min-width: 0; }
.investigations-link { border: 1px solid var(--meta-border); border-radius: 6px; padding: 5px 8px; color: var(--meta-text-main); background: transparent; white-space: nowrap; cursor: pointer; }
.page-link { display: inline-flex; gap: 8px; align-items: center; margin: 10px 8px 0 0; padding: 5px 12px; border: 1px solid var(--meta-primary); border-radius: 6px; color: var(--meta-text-main); background: var(--meta-primary-dim); text-decoration: none; }
.page-link:hover, .page-link:focus-visible { color: var(--meta-primary); }
.evidence-mode { color: var(--meta-text-main); white-space: nowrap; font-size: 13px; }
.traffic-agent-page :deep(.workbench-header) { flex-wrap: wrap; column-gap: 12px; row-gap: 6px; }
.reasoning option { color: #16314a; background: white; }
.reasoning:focus-visible { outline: 2px solid #63caff; outline-offset: 2px; }
</style>
