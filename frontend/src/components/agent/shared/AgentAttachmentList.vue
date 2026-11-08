<script setup lang="ts">
import { Paperclip, Close } from '@element-plus/icons-vue'
import type { AgentAttachment, AgentMediaPreview } from '../../../types/agent'
defineProps<{ attachments: AgentAttachment[]; removable?: boolean; disabled?: boolean }>()
defineEmits<{ (event: 'remove', id: string): void; (event: 'preview', value: AgentMediaPreview): void }>()
const kindLabel = { video: '视频', image: '图片', text: '文本' }
</script>

<template>
  <div v-if="attachments.length" class="attachment-list" aria-label="消息附件">
    <div v-for="attachment in attachments" :key="attachment.id" class="attachment-card">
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
