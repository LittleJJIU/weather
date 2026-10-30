<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { Paperclip, Top } from '@element-plus/icons-vue'
const props = defineProps<{
  modelValue: string
  ready: boolean
  attachmentLabel?: string
  remoteChat?: boolean
  pending?: boolean
  remote?: boolean
  sending?: boolean
}>()

const isRemote = computed(() => !!(props.remoteChat || props.remote))
const isSending = computed(() => !!(props.pending || props.sending))
const emit = defineEmits<{ (event: 'update:modelValue', value: string): void; (event: 'send'): void }>()
const textarea = ref<HTMLTextAreaElement>()
function resize() {
  const element = textarea.value
  if (!element) return
  element.style.height = 'auto'
  element.style.height = `${Math.min(element.scrollHeight, 160)}px`
  element.style.overflowY = element.scrollHeight > 160 ? 'auto' : 'hidden'
}
function send() {
  if (!props.ready || isSending.value || !props.modelValue.trim()) return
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
      <label class="sr-only" for="agent-message-input">消息内容</label>
      <textarea
        id="agent-message-input"
        ref="textarea"
        :value="modelValue"
        :disabled="!ready"
        rows="2"
        :maxlength="isRemote ? 4000 : 20000"
        :placeholder="remoteChat
          ? '输入你的问题，与巡检辅助智能体对话…'
          : remote
            ? '输入交通问题，查询或分析业务数据…'
            : '输入你的问题，在本地保存会话…'"
        @input="onInput"
        @keydown="onKeydown"
      ></textarea>

      <div class="composer-toolbar">
        <button
          type="button"
          class="attachment-entry"
          disabled
          :title="`${attachmentLabel || '附件上传'}待接入`"
        >
          <Paperclip />{{ attachmentLabel || '附件上传' }}
          <span>待接入</span>
        </button>

        <button
          type="submit"
          class="send-button"
          :disabled="!ready || isSending || !modelValue.trim()"
          :aria-label="isRemote ? '发送消息' : '发送消息（仅本地保存）'"
        >
          <Top /><span>{{ isSending ? '等待中' : '发送' }}</span>
        </button>
      </div>
    </form>

    <div class="composer-caption">
      <span>{{ isRemote
        ? '会话保存在本机 · 问题及必要上下文会发送至模型，请勿输入密钥'
        : '模型待接入 · 消息仅保存在本地'
      }}</span>
      <span>Enter 发送 · Shift + Enter 换行</span>
    </div>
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
.send-button { display: flex; align-items: center; gap: 6px; padding: 8px 14px; border-radius: 8px; background: linear-gradient(135deg, rgba(0, 195, 255, .55), rgba(0, 115, 245, .7)); color: var(--meta-text-main); border: 1px solid var(--meta-primary-dim); }
@media (max-width: 600px) { .composer-area { padding: 8px 12px 12px; } }
</style>
