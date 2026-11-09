<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { Paperclip, Top } from '@element-plus/icons-vue'
import AgentAttachmentList from './AgentAttachmentList.vue'
import type { AgentAttachment, AgentMediaPreview } from '../../../types/agent'
const props = defineProps<{
  modelValue: string
  ready: boolean
  attachmentLabel?: string
  remote: boolean
  sending: boolean
  placeholder: string
  submitDisabled?: boolean
  attachments?: AgentAttachment[]
  attachmentsEnabled?: boolean
  attachmentAccept?: string
  uploading?: boolean
  attachmentHint?: string
}>()

const emit = defineEmits<{ (event: 'update:modelValue', value: string): void; (event: 'send'): void;
  (event: 'upload', files: File[]): void; (event: 'remove-attachment', id: string): void;
  (event: 'preview', value: AgentMediaPreview): void }>()
const textarea = ref<HTMLTextAreaElement>()
const picker = ref<HTMLInputElement>()
function pickFiles(event: Event) {
  const input = event.target as HTMLInputElement
  if (props.ready && !props.sending && !props.uploading) emit('upload', Array.from(input.files || []))
  input.value = ''
}
function resize() {
  const element = textarea.value
  if (!element) return
  element.style.height = 'auto'
  element.style.height = `${Math.min(element.scrollHeight, 160)}px`
  element.style.overflowY = element.scrollHeight > 160 ? 'auto' : 'hidden'
}
function send() {
  if (!props.ready || props.sending || props.uploading || props.submitDisabled || !props.modelValue.trim()) return
  emit('send')
  void nextTick(() => textarea.value?.focus())
}
function onKeydown(event: KeyboardEvent) {
  // Chinese/Japanese IME confirmation must never send a message.
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault()
    send()
  }
}
function onInput(event: Event) {
  emit('update:modelValue', (event.target as HTMLTextAreaElement).value)
  resize()
}
watch(() => props.modelValue, () => { void nextTick(resize) })
onMounted(resize)
function fillPrompt(value: string) {
  emit('update:modelValue', value)
  void nextTick(() => { resize(); textarea.value?.focus() })
}
defineExpose({ fillPrompt })
</script>

<template>
  <div class="composer-area">
    <form class="composer-box" @submit.prevent="send">
      <AgentAttachmentList :attachments="attachments || []" removable :disabled="sending || uploading"
        @remove="emit('remove-attachment', $event)" @preview="emit('preview', $event)" />
      <label class="sr-only" for="agent-message-input">消息内容</label>
      <textarea
        id="agent-message-input"
        ref="textarea"
        :value="modelValue"
        :disabled="!ready"
        rows="2"
        :maxlength="remote ? 4000 : 20000"
        :placeholder="placeholder"
        @input="onInput"
        @keydown="onKeydown"
      ></textarea>

      <div class="composer-toolbar">
        <input v-if="attachmentsEnabled" ref="picker" type="file" multiple class="sr-only" tabindex="-1"
          :accept="attachmentAccept" aria-label="选择视频、图片或文本附件" @change="pickFiles" />
        <button
          type="button"
          class="attachment-entry"
          :disabled="!attachmentsEnabled || !ready || sending || uploading"
          :title="attachmentsEnabled ? '上传视频、图片或文本，确认发送后交给模型分析' : `${attachmentLabel || '附件上传'}待接入`"
          @click="picker?.click()"
        >
          <Paperclip />{{ attachmentLabel || '附件上传' }}
          <span>{{ attachmentsEnabled ? uploading ? '准备中…' : '视频 / 图片 / 文本' : '待接入' }}</span>
        </button>

        <button
          type="submit"
          class="send-button"
          :disabled="!ready || sending || uploading || submitDisabled || !modelValue.trim()"
          :aria-label="remote ? '发送消息' : '发送消息（仅本地保存）'"
        >
          <Top /><span>{{ sending ? '等待中' : '发送' }}</span>
        </button>
      </div>
      <p v-if="attachmentsEnabled && attachments?.length && attachmentHint !== ''" class="media-hint">{{ attachmentHint ?? '附件随本条消息发送，可移除；视频按时间抽帧复核，完整过程请结合原录像核对。' }}</p>
    </form>

  </div>
</template>

<style scoped>
.composer-area { flex-shrink: 0; width: 100%; max-width: 936px; padding: 12px 28px 20px; margin: 0 auto; }
.composer-box { background: rgba(2, 42, 98, .75); border: 1px solid var(--meta-border); border-radius: 14px; padding: 16px; box-shadow: 0 4px 24px rgba(0, 20, 75, .15); }
.composer-box:focus-within { border-color: var(--meta-primary); }
textarea { display: block; resize: none; width: 100%; min-height: 48px; max-height: 160px; background: transparent; border: none; outline: none; color: var(--meta-text-main); font: inherit; font-size: 14px; line-height: 1.7; }
textarea::placeholder { color: var(--meta-text-sub); opacity: .65; }
.composer-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding-top: 10px; }
.attachment-entry { display: flex; align-items: center; gap: 6px; font-size: 12px; background: none; border: none; color: var(--meta-text-sub); }
.attachment-entry span { border: 1px solid var(--meta-primary-dim); border-radius: 4px; padding: 2px 5px; font-size: 10px; }
.media-hint { margin: 8px 0 0; color: var(--meta-text-sub); font-size: 11px; line-height: 1.6; }
.composer-toolbar { flex-wrap: wrap; }
.send-button { display: flex; align-items: center; gap: 6px; padding: 8px 14px; border-radius: 8px; background: linear-gradient(135deg, rgba(0, 195, 255, .55), rgba(0, 115, 245, .7)); color: var(--meta-text-main); border: 1px solid var(--meta-primary-dim); }
@media (max-width: 600px) { .composer-area { padding: 8px 12px 12px; } }
</style>
