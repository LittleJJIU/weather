<script setup lang="ts">
import InspectionResultImages from '../inspection/InspectionResultImages.vue'
import { computed } from 'vue'
import { Paperclip, Close } from '@element-plus/icons-vue'
import type { AgentAttachment, AgentMediaPreview } from '../../../types/agent'
const props = defineProps<{ attachments: AgentAttachment[]; removable?: boolean; disabled?: boolean; inlineDerived?: boolean }>()
defineEmits<{ (event: 'remove', id: string): void; (event: 'preview', value: AgentMediaPreview): void }>()
const kindLabel = { video: '视频', image: '图片', text: '文本' }
const fileCards = computed(() => props.attachments.filter(attachment =>
  !(props.inlineDerived && attachment.kind === 'image' && attachment.metadata?.derived === true)))
</script>

<template>
  <InspectionResultImages v-if="inlineDerived && attachments.some(a => a.metadata?.derived === true)" :attachments="attachments" @preview="$emit('preview', $event)" />
  <div v-if="fileCards.length" class="attachment-list" aria-label="消息附件">
    <div v-for="attachment in fileCards" :key="attachment.id" class="attachment-card">
      <button type="button" class="attachment-preview" :disabled="attachment.available === false" :title="`预览${attachment.name}`"
        @click="$emit('preview', { attachment })">
        <Paperclip /><span class="attachment-name">{{ attachment.name }}</span>
        <small>{{ attachment.available === false ? '已删除或过期' : kindLabel[attachment.kind] }} · {{ (attachment.size / 1024 / 1024).toFixed(2) }} MB</small>
      </button>
      <button v-if="removable" type="button" class="attachment-remove" :disabled="disabled"
        :aria-label="`移除附件${attachment.name}`" @click="$emit('remove', attachment.id)"><Close /></button>
    </div>
  </div>
</template>

<style scoped>
.attachment-list { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
.attachment-card { display: flex; min-width: 0; max-width: 100%; align-items: center; border: 1px solid var(--meta-border); border-radius: 8px; background: rgba(3, 37, 78, .55); }
.attachment-preview { display: flex; flex-wrap: wrap; min-width: 0; align-items: center; gap: 6px; border: 0; padding: 8px; background: transparent; color: var(--meta-text-main); text-align: left; }
.attachment-preview svg { width: 15px; flex-shrink: 0; }
.attachment-name { max-width: 220px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
small { font-size: 11px; color: var(--meta-text-sub); }
.attachment-remove { border: 0; padding: 8px; background: transparent; color: var(--meta-text-sub); }
.attachment-remove svg { width: 14px; }
</style>
