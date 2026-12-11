<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { cancelEventSimulation, deleteEventSimulation, getEventSimulation, getSimulationHistory, parseSimulationEventId } from '../../api/eventSimulation'
import { useAuthStore } from '../../store/auth'
import type { EventSimulationStatus, SimulationHistoryItem, SimulationHistoryPage } from '../../types/eventSimulation'

const props = defineProps<{ currentId: string; autoRestore: boolean }>()
const emit = defineEmits<{
  (event: 'select', item: SimulationHistoryItem): void
  (event: 'deleted', item: SimulationHistoryItem, next: SimulationHistoryItem | null): void
}>()
const auth = useAuthStore()
const root = ref<HTMLElement>()
const open = ref(props.autoRestore)
const loading = ref(false)
const error = ref('')
const deletingId = ref('')
const deleteError = ref('')
const eventSearch = ref('')
const status = ref<EventSimulationStatus | ''>('')
const page = ref<SimulationHistoryPage>({ items: [], total: 0, offset: 0, limit: 10, has_more: false })
const labels: Record<EventSimulationStatus, string> = {
  completed: '已完成', running: '重建中', queued: '排队中', failed: '失败', cancelled: '已取消', needs_evidence: '证据不足', deleting: '清理中',
}
let controller = new AbortController()
let revision = 0
let restored = false
let deletionController = new AbortController()

async function remove(item: SimulationHistoryItem) {
  if (deletingId.value) return
  const active = item.status === 'queued' || item.status === 'running'
  const name = item.event_id ? `事件 #${item.event_id}` : item.title
  if (!window.confirm(`删除${name}的这次重建记录和全部重建文件？此操作无法恢复。${active ? '\n正在处理的任务会先取消。' : ''}`)) return
  const identity = auth.sessionKey
  const signal = deletionController.signal
  deletingId.value = item.id
  deleteError.value = ''
  try {
    if (active) {
      let task = await cancelEventSimulation(item.id, signal)
      const deadline = Date.now() + 60000
      while (task.status === 'queued' || task.status === 'running') {
        if (Date.now() >= deadline) throw new Error('任务取消仍在处理中，请稍后重试删除。')
        await new Promise(resolve => setTimeout(resolve, 500))
        if (signal.aborted || auth.sessionKey !== identity) return
        task = await getEventSimulation(item.id, signal)
      }
    }
    await deleteEventSimulation(item.id, signal)
  } catch (cause: any) {
    if (signal.aborted || auth.sessionKey !== identity) return
    if (cause.response?.status !== 404) {
      deleteError.value = cause.response?.data?.detail || cause.message || '删除未完成，请重试。'
      deletingId.value = ''
      return
    }
  }
  if (signal.aborted || auth.sessionKey !== identity) return
  page.value.items = page.value.items.filter(row => row.id !== item.id)
  const offset = page.value.offset && !page.value.items.length ? Math.max(0, page.value.offset - page.value.limit) : page.value.offset
  await load(offset)
  if (signal.aborted || auth.sessionKey !== identity) return
  emit('deleted', item, page.value.items[0] || null)
  deletingId.value = ''
}

function restoreLatest() {
  if (props.autoRestore && !restored && page.value.items.length) {
    restored = true
    select(page.value.items[0])
  }
}

async function load(offset = 0) {
  controller.abort()
  controller = new AbortController()
  const current = ++revision
  const query = eventSearch.value.trim()
  const eventId = query ? parseSimulationEventId(query) : null
  if (query && !eventId) {
    loading.value = false
    error.value = '请输入有效的事件编号。'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const result = await getSimulationHistory({ offset, limit: 10, status: status.value || undefined,
      event_id: eventId || undefined }, controller.signal)
    if (current !== revision) return
    if (!Array.isArray(result.items) || !Number.isSafeInteger(result.total)) throw new Error('Invalid history response')
    page.value = result
    if (!query && !status.value && offset === 0) restoreLatest()
  } catch (cause: any) {
    if (current !== revision || controller.signal.aborted) return
    error.value = cause.response?.status === 403 ? '当前账号没有查看重建记录的权限。' : '无法读取重建记录，请重试。'
  } finally {
    if (current === revision) loading.value = false
  }
}

function select(item: SimulationHistoryItem) {
  open.value = false
  emit('select', item)
}

function toggle() {
  open.value = !open.value
  if (open.value) void load(0)
}

function closeOutside(event: PointerEvent) {
  if (!root.value?.contains(event.target as Node)) open.value = false
}

watch(() => auth.isAuthenticated ? auth.sessionKey : '', identity => {
  revision++
  controller.abort()
  page.value = { items: [], total: 0, offset: 0, limit: 10, has_more: false }
  deletionController.abort()
  deletionController = new AbortController()
  deletingId.value = ''
  deleteError.value = ''
  restored = false
  if (identity) void load()
}, { immediate: true })
watch(() => props.autoRestore, restoreLatest)
onMounted(() => document.addEventListener('pointerdown', closeOutside))
onBeforeUnmount(() => {
  revision++
  controller.abort()
  deletionController.abort()
  document.removeEventListener('pointerdown', closeOutside)
})
</script>

<template>
  <div ref="root" class="reconstruction-history" @keydown.esc="open = false">
    <button class="history-toggle" :aria-expanded="open" aria-controls="reconstruction-history-panel" @click="toggle">重建记录</button>
    <section v-if="open" id="reconstruction-history-panel" class="history-panel" aria-label="重建记录">
      <header><strong>重建记录</strong><button class="close-history" aria-label="关闭重建记录" @click="open = false">×</button></header>
      <form class="history-filters" @submit.prevent="load(0)">
        <input v-model="eventSearch" inputmode="numeric" placeholder="事件编号" aria-label="按事件编号筛选" />
        <select v-model="status" aria-label="筛选重建状态" @change="load(0)">
          <option value="">全部状态</option><option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
        </select>
        <button type="submit" :disabled="loading">查询</button>
      </form>
      <p v-if="deleteError" class="delete-error" role="alert">{{ deleteError }}</p>
      <div v-if="error" class="history-message" role="alert">{{ error }} <button @click="load(page.offset)">重试</button></div>
      <div v-else-if="loading" class="history-message">正在读取记录…</div>
      <div v-else-if="!page.items.length" class="history-message">暂无符合条件的重建记录</div>
      <div v-else class="history-list">
        <div v-for="item in page.items" :key="item.id" class="history-row">
        <button class="history-item" :aria-current="currentId === item.id ? 'true' : undefined" @click="select(item)">
          <span class="history-description"><strong><template v-if="item.event_id">#{{ item.event_id }} · </template>{{ item.title }}</strong><small>{{ item.source_kind === 'upload' ? '手动上传' : item.device_id || '事件录像' }} · {{ item.created_at.replace('T', ' ').slice(0, 19) }}</small></span>
          <span class="history-status" :class="item.status">{{ labels[item.status] }}{{ item.status === 'running' ? ` ${item.progress}%` : '' }}</span>
        </button>
        <button class="history-delete" :aria-label="`删除${item.event_id ? '事件 #' + item.event_id : item.title} 的重建记录`" :disabled="!!deletingId" @click="remove(item)">{{ deletingId === item.id ? '清理中…' : '删除' }}</button>
        </div>
      </div>
      <footer><span>共 {{ page.total }} 条</span><div><button :disabled="loading || !page.offset" @click="load(Math.max(0, page.offset - page.limit))">上一页</button><button :disabled="loading || !page.has_more" @click="load(page.offset + page.limit)">下一页</button></div></footer>
    </section>
  </div>
</template>

<style scoped>
.reconstruction-history { position:static; }
button,input,select { font:inherit; font-size:12px; border:1px solid var(--sf-border); color:var(--sf-text); background:var(--sf-input); border-radius:6px; padding:8px 11px; }
button { cursor:pointer; }
button:hover { background:var(--sf-hover); }
button:disabled { opacity:.4; cursor:default; }
.history-toggle { border:0; border-radius:3px; padding:4px 0; color:var(--sf-muted); background:transparent; font-size:12px; }
.history-toggle:hover,.history-toggle[aria-expanded=true] { color:var(--sf-accent-soft); background:transparent; }
.history-toggle:focus-visible { outline:2px solid var(--sf-accent-soft); outline-offset:4px; }
.history-panel { position:absolute; right:0; top:calc(100% + 9px); z-index:30; width:min(600px,calc(100vw - 56px)); background:var(--sf-panel-solid); border:1px solid var(--sf-border); border-radius:10px; box-shadow:0 16px 48px #0009; overflow:hidden; }
header { display:flex; align-items:center; justify-content:space-between; padding:13px 16px; border-bottom:1px solid var(--sf-border); }
header strong { color:var(--sf-text); font-size:13px; font-weight:500; }
.close-history { border:0; background:transparent; padding:2px 6px; font-size:20px; }
.history-filters { display:flex; gap:8px; padding:12px 16px; }
input { min-width:0; flex:1; width:100%; }
select { max-width:135px; }
.history-list { max-height:330px; overflow:auto; padding:0 8px; }
.history-row { display:flex; align-items:center; gap:8px; border-bottom:1px solid var(--sf-border); }
.history-item { flex:1; min-width:0; display:flex; align-items:center; gap:12px; justify-content:space-between; text-align:left; border:1px solid transparent; border-radius:5px; background:transparent; padding:13px 9px; }
.history-delete { color:var(--sf-danger); border-color:#805252; background:transparent; font-size:11px; padding:6px 8px; flex-shrink:0; }
.delete-error { padding:0 16px; font-size:12px; color:var(--sf-danger); }
.history-item[aria-current=true] { background:var(--sf-active); border-color:#487b91; }
.history-description { display:grid; gap:7px; min-width:0; }
.history-description strong { font-size:12px; font-weight:500; overflow-wrap:anywhere; }
.history-description small { font-size:10px; color:var(--sf-muted); overflow-wrap:anywhere; }
.history-status { color:var(--sf-muted); font-size:11px; flex-shrink:0; }
.history-status.completed { color:var(--sf-success); }
.history-status.failed,.history-status.needs_evidence { color:var(--sf-warning); }
.history-status.running { color:var(--sf-accent-soft); }
.history-message { padding:24px 16px; font-size:12px; color:var(--sf-muted); }
footer { display:flex; justify-content:space-between; align-items:center; padding:12px 16px; border-top:1px solid var(--sf-border); font-size:10px; color:var(--sf-muted); }
footer>div { display:flex; gap:8px; }
footer button { font-size:11px; padding:6px 8px; }
@media(max-width:560px) { .history-panel { width:calc(100vw - 30px); } .history-filters { padding:10px; gap:5px; } .history-filters input { width:80px; } select { max-width:110px; } }
</style>
