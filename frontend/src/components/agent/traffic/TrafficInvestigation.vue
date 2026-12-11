<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import AgentMessage from '../shared/AgentMessage.vue'
import { trafficErrorMessage } from '../../../api/agent/traffic'
import { cancelInvestigation, getInvestigation, isActiveInvestigation, listInvestigations } from '../../../api/agent/investigations'
import type { InvestigationRun } from '../../../api/agent/investigations'
import type { AgentMediaPreview, AgentMessage as Message } from '../../../types/agent'

const props = defineProps<{ runId?: string; canReview: boolean }>()
const emit = defineEmits<{
  (event: 'close'): void
  (event: 'select', id: string): void
  (event: 'review-again', eventId: number): void
  (event: 'preview', selection: AgentMediaPreview): void
}>()
const labels = {
  queued: '排队中', running: '复核中', cancel_requested: '正在取消',
  cancelled: '已取消', completed: '已完成', partial: '部分完成',
  needs_evidence: '需要补充证据', failed: '未完成',
}
const stages: Record<string, string> = {
  preparing: '读取录像、规则和原目标', observing: '观察时序画面',
  summarizing: '汇总各段观察', validating: '核对结论引用',
}
const ruleSources = {
  event_snapshot: '事发时快照', current_reference: '当前配置，仅供参照', unavailable: '缺少规则资料',
}
const dateTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
})
const pageSize = 20
const history = ref<InvestigationRun[]>([])
const hasMore = ref(false)
const historyLoading = ref(false)
const historyError = ref('')
const selected = ref<InvestigationRun>()
const busy = ref(false)
const error = ref('')
const canCancel = computed(() => selected.value?.status === 'queued' || selected.value?.status === 'running')
const result = computed<Message | undefined>(() => {
  const run = selected.value
  if (!run?.result) return
  return { id: run.id, role: 'assistant', content: run.result.message, status: 'completed',
    createdAt: Date.parse(run.updatedAt), warning: run.result.warning || undefined, evidence: run.result.evidence,
    investigationRunId: run.id, citedFrames: run.citedFrames }
})
const historyController = new AbortController()
let viewController: AbortController
let pollTimer: ReturnType<typeof setTimeout> | undefined

async function loadHistory(more = false) {
  if (historyLoading.value) return
  const signal = historyController.signal
  historyLoading.value = true
  historyError.value = ''
  try {
    const rows = await listInvestigations(more ? history.value.length : 0, pageSize, signal)
    if (signal.aborted) return
    history.value = more ? [...new Map([...history.value, ...rows].map(run => [run.id, run])).values()] : rows
    hasMore.value = rows.length === pageSize
  } catch (cause) {
    if (!signal.aborted) historyError.value = trafficErrorMessage(cause)
  } finally {
    if (!signal.aborted) historyLoading.value = false
  }
}

function remember(run: InvestigationRun) {
  const summary = { ...run, result: null, citedFrames: [] }
  const index = history.value.findIndex(item => item.id === run.id)
  if (index >= 0) history.value.splice(index, 1, summary)
  else if (history.value.length < pageSize || !hasMore.value) {
    history.value.push(summary)
    history.value.sort((a, b) => b.createdAt.localeCompare(a.createdAt) || b.id.localeCompare(a.id))
  }
}

function show(run: InvestigationRun, signal: AbortSignal) {
  if (signal.aborted) return
  selected.value = run
  remember(run)
  clearTimeout(pollTimer)
  if (isActiveInvestigation(run.status)) {
    pollTimer = setTimeout(() => { void refresh(run.id, signal) }, 2000)
  }
}

async function refresh(id: string, signal = viewController.signal) {
  try {
    const run = await getInvestigation(id, signal)
    if (signal.aborted || busy.value) return
    error.value = ''
    show(run, signal)
  } catch (cause) {
    if (!signal.aborted) error.value = trafficErrorMessage(cause)
  }
}

watch(() => props.runId, runId => {
  viewController?.abort()
  clearTimeout(pollTimer)
  viewController = new AbortController()
  selected.value = undefined
  busy.value = false
  error.value = ''
  if (runId) void refresh(runId)
}, { immediate: true })

async function cancel() {
  if (!selected.value || !canCancel.value || busy.value) return
  const id = selected.value.id
  const signal = viewController.signal
  busy.value = true
  error.value = ''
  clearTimeout(pollTimer)
  try {
    show(await cancelInvestigation(id, signal), signal)
  } catch (cause) {
    if (!signal.aborted) error.value = trafficErrorMessage(cause)
  } finally {
    if (!signal.aborted) busy.value = false
  }
}

void loadHistory()
onBeforeUnmount(() => {
  viewController.abort()
  historyController.abort()
  clearTimeout(pollTimer)
})
</script>

<template>
  <section class="investigation-workspace" aria-labelledby="investigation-heading">
    <header class="investigation-header">
      <h2 id="investigation-heading">Traffic 事件复核</h2>
      <button type="button" @click="emit('close')">返回对话</button>
    </header>
    <div class="investigation-body">
      <aside class="investigation-history" aria-label="复核记录">
        <h3>复核记录</h3>
        <p v-if="historyError" role="alert">{{ historyError }} <button type="button" @click="loadHistory()">重试</button></p>
        <p v-else-if="!history.length">{{ historyLoading ? '正在读取记录…' : '暂无复核记录' }}</p>
        <button v-for="run in history" :key="run.id" type="button" class="investigation-history-item"
          :aria-current="runId === run.id ? 'true' : undefined" @click="emit('select', run.id)">
          <strong>事件 #{{ run.eventId }} · {{ run.event.kind }}</strong>
          <span>{{ dateTime.format(new Date(run.createdAt)) }} · {{ labels[run.status] }}</span>
        </button>
        <button v-if="hasMore" type="button" :disabled="historyLoading" @click="loadHistory(true)">更早记录</button>
      </aside>
      <div class="investigation-content">
        <p v-if="error" class="investigation-error" role="alert">
          {{ error }}
          <button v-if="runId" type="button" @click="refresh(runId)">刷新进度</button>
        </p>
        <template v-if="selected">
          <div class="investigation-toolbar">
            <h3>事件 #{{ selected.eventId }} · {{ selected.event.kind }}</h3>
            <button v-if="canCancel" type="button" :disabled="busy" @click="cancel">取消复核</button>
            <button v-else-if="canReview && selected.status !== 'cancel_requested'"
              type="button" @click="emit('review-again', selected.eventId)">重新复核</button>
          </div>
          <p role="status"><strong>{{ labels[selected.status] }}</strong>
            <template v-if="selected.status === 'running' && stages[selected.stage]"> · {{ stages[selected.stage] }}</template>
          </p>
          <p v-if="selected.error" role="alert">{{ selected.error.message }}</p>
          <details>
            <summary>复核问题</summary>
            <p class="investigation-question">{{ selected.question }}</p>
          </details>
          <details :open="!!result">
            <summary>规则依据 · {{ ruleSources[selected.event.ruleSource] }}</summary>
            <ul v-if="selected.event.directions.length">
              <li v-for="direction in selected.event.directions" :key="direction.label">
                {{ direction.lane }} · {{ direction.label }} · {{ direction.imageDirection }}
              </li>
            </ul>
            <p v-if="selected.event.ruleSnapshotId">版本 {{ selected.event.ruleSnapshotId }}</p>
          </details>
          <AgentMessage v-if="result" :message="result" label="Traffic" @preview="emit('preview', $event)" />
        </template>
        <p v-else-if="runId && !error" role="status">正在读取复核结果…</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.investigation-workspace { display: flex; flex-direction: column; width: 100%; min-height: 0; color: var(--meta-text-main); }
.investigation-header, .investigation-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.investigation-header { padding: 14px 20px; border-bottom: 1px solid var(--meta-border); }
.investigation-header h2, .investigation-toolbar h3, .investigation-history h3 { margin: 0; font-size: 16px; }
.investigation-body { display: grid; grid-template-columns: minmax(190px, 260px) minmax(0, 1fr); min-height: 0; flex: 1; }
.investigation-history, .investigation-content { min-width: 0; overflow: auto; padding: 16px; }
.investigation-history { border-right: 1px solid var(--meta-border); }
.investigation-history-item { display: grid; width: 100%; gap: 4px; margin: 8px 0; text-align: left; }
.investigation-history-item span, .investigation-content details { font-size: 13px; color: var(--meta-text-sub); }
.investigation-history-item[aria-current] { background: var(--meta-primary-dim); border-color: var(--meta-primary); }
.investigation-workspace button {
  padding: 7px 10px; border: 1px solid var(--meta-border); border-radius: 6px;
  color: inherit; background: transparent; font: inherit;
}
.investigation-workspace button { cursor: pointer; }
.investigation-workspace button:disabled { opacity: .55; cursor: default; }
.investigation-error { color: var(--meta-accent-warning); }
.investigation-content details { margin: 10px 0; overflow-wrap: anywhere; }
.investigation-question { white-space: pre-wrap; }
@media (max-width: 760px) {
  .investigation-body { grid-template-columns: 1fr; grid-template-rows: minmax(0, auto) minmax(0, 1fr); }
  .investigation-history { max-height: 30vh; border-right: 0; border-bottom: 1px solid var(--meta-border); }
}
</style>
