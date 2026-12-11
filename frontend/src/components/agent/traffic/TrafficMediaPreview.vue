<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ElDialog } from 'element-plus'
import { getTrafficAttachment, trafficErrorMessage } from '../../../api/agent/traffic'
import { useAuthStore } from '../../../store/auth'
import type { AgentMediaPreview } from '../../../types/agent'
import EvidenceVideo from '../../media/EvidenceVideo.vue'

const props = defineProps<{ selection: AgentMediaPreview | null }>()
const emit = defineEmits<{ (event: 'close'): void }>()
const auth = useAuthStore()
const url = ref('')
const text = ref('')
const loading = ref(false)
const error = ref('')
let controller: AbortController | null = null
let revision = 0
const imageTypes: Record<string, string> = { jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', webp: 'image/webp' }
function clear() {
  revision += 1
  controller?.abort()
  controller = null
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = ''; text.value = ''; error.value = ''; loading.value = false
}
watch(() => props.selection, async selection => {
  clear()
  if (!selection) return
  const current = revision
  const token = auth.sessionKey
  const abort = new AbortController()
  controller = abort
  loading.value = true
  try {
    const blob = await getTrafficAttachment(selection.attachment.id, abort.signal, selection.investigationRunId)
    if (current !== revision || auth.sessionKey !== token) return
    if (selection.attachment.kind === 'text') {
      const value = await blob.text()
      if (current === revision && auth.sessionKey === token) text.value = value
    }
    else {
      const suffix = selection.attachment.name.split('.').at(-1)?.toLowerCase()
      const type = selection.attachment.kind === 'image'
        ? imageTypes[suffix || ''] || 'application/octet-stream'
        : suffix === 'webm' ? 'video/webm' : 'video/mp4'
      url.value = URL.createObjectURL(new Blob([blob], { type }))
    }
  } catch (cause) {
    if (current === revision) error.value = trafficErrorMessage(cause)
  } finally { if (current === revision) loading.value = false }
}, { immediate: true })
watch(() => auth.sessionKey, () => { clear(); emit('close') })
onBeforeUnmount(clear)
</script>

<template>
  <ElDialog :model-value="!!selection" :title="selection?.attachment.name || '附件预览'" width="min(900px, 94vw)"
    append-to-body destroy-on-close @close="emit('close')">
    <p v-if="loading" role="status">正在读取附件…</p>
    <p v-else-if="error" role="alert">{{ error }}</p>
    <template v-else>
      <EvidenceVideo v-if="url && selection?.attachment.kind === 'video'" :src="url"
        :event-id="selection.investigationRunId ? undefined : selection.attachment.eventId" :initial-time="selection.timestamp"
        @error="error = '浏览器无法播放此编码，可下载原文件核对。'" />
      <img v-else-if="url" :src="url" alt="复核图片附件" />
      <pre v-else>{{ text }}</pre>
      <p v-if="selection?.timestamp !== undefined">证据时间点：视频内 {{ selection.timestamp.toFixed(3) }} 秒</p>
    </template>
    <a v-if="url" :href="url" :download="selection?.attachment.name">下载原文件</a>
  </ElDialog>
</template>

<style scoped>
img { display: block; width: 100%; max-height: 65vh; object-fit: contain; background: #071727; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 60vh; overflow: auto; }
p { line-height: 1.7; }
</style>
