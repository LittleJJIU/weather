<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { AgentAttachment, AgentMediaPreview } from '../../../types/agent'
import { useAuthStore } from '../../../store/auth'
import { getInspectionAttachment } from '../../../api/agent/inspection'
const props = defineProps<{ attachments: AgentAttachment[] }>()
defineEmits<{ (event: 'preview', value: AgentMediaPreview): void }>()
const auth = useAuthStore()
const pictures = computed(() => props.attachments.filter(a => a.kind === 'image' && a.metadata?.derived === true).flatMap(overlay => {
  const original = overlay.metadata?.sourceAttachment as AgentAttachment | undefined
  return [...(original?.id && original.kind === 'image' ? [{ attachment: original, label: '原图' }] : []),
    { attachment: overlay, label: 'SegMAN 分割结果' }]
}))
const urls = ref<Record<string, string>>({}), failed = ref<Record<string, boolean>>({})
const retryKey = ref(0)
let controller: AbortController | null = null, revision = 0
function clear() {
  revision++; controller?.abort(); controller = null
  Object.values(urls.value).forEach(url => URL.revokeObjectURL(url))
  urls.value = {}; failed.value = {}
}
watch(() => [auth.sessionKey, retryKey.value, JSON.stringify(pictures.value)], async () => {
  clear()
  const version = revision
  controller = new AbortController()
  const signal = controller.signal
  // At most three attached files; each comparison needs at most two private requests.
  const unique = new Map(pictures.value.map(({ attachment }) => [attachment.id, attachment]))
  await Promise.all([...unique.values()].map(async attachment => {
    if (attachment.available === false) return
    try {
      const blob = await getInspectionAttachment(attachment.id, signal)
      if (version !== revision) return
      if (!blob.type.startsWith('image/')) throw new Error('Not an image')
      urls.value[attachment.id] = URL.createObjectURL(blob)
    } catch {
      if (version === revision) failed.value[attachment.id] = true
    }
  }))
}, { immediate: true })
onBeforeUnmount(clear)
function imageFailed(id: string) {
  if (urls.value[id]) URL.revokeObjectURL(urls.value[id])
  delete urls.value[id]; failed.value[id] = true
}
</script>

<template>
  <div v-if="pictures.length" class="inspection-result-images" aria-label="裂缝检测图片对照">
    <figure v-for="({ attachment, label }, index) in pictures" :key="attachment.id + '-' + index">
      <button type="button" class="result-image-preview" :disabled="attachment.available === false || !urls[attachment.id]"
        :aria-label="`预览${label}`" @click="$emit('preview', { attachment })">
        <img v-if="urls[attachment.id]" :src="urls[attachment.id]" :alt="label" @error="imageFailed(attachment.id)" />
        <span v-else>{{ attachment.available === false ? '已删除或过期' : failed[attachment.id] ? '图片加载失败' : '图片加载中…' }}</span>
      </button>
      <figcaption>{{ label }}<button v-if="failed[attachment.id]" type="button" class="image-retry" @click="retryKey++">重新加载</button></figcaption>
    </figure>
  </div>
</template>

<style scoped>
.inspection-result-images { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); width: 100%; gap: 10px; margin: 12px 0; }
figure { margin: 0; min-width: 0; padding: 8px; border: 1px solid var(--meta-border); border-radius: 8px; background: rgba(3, 37, 78, .55); }
.result-image-preview { display: flex; justify-content: center; align-items: center; width: 100%; height: 200px; padding: 0; border: 0; border-radius: 5px; overflow: hidden; background: rgba(0, 10, 28, .4); color: var(--meta-text-sub); cursor: pointer; }
.result-image-preview:disabled { cursor: default; }
img { width: 100%; height: 100%; object-fit: contain; }
figcaption { padding-top: 8px; font-size: 12px; color: var(--meta-text-sub); }
.image-retry { margin-left: 8px; border: 0; background: transparent; color: var(--meta-primary); cursor: pointer; }
.result-image-preview:focus-visible { outline: 2px solid var(--meta-primary); }
@media (max-width: 600px) { .result-image-preview { height: 140px; } }
</style>
