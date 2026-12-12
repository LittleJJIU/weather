<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ChatDotRound, Right, Bottom } from '@element-plus/icons-vue'
import AgentMessageView from './AgentMessage.vue'
import type { AgentConversation, AgentMediaPreview, AgentWorkspaceConfig } from '../../../types/agent'
const props = defineProps<{ config: AgentWorkspaceConfig; conversation: AgentConversation | null; ready: boolean;
  retryEnabled?: boolean; hasMore?: boolean; loadingHistory?: boolean }>()
const emit = defineEmits<{ (event: 'suggestion', prompt: string): void; (event: 'retry', id: string): void;
  (event: 'load-older'): void; (event: 'preview', value: AgentMediaPreview): void }>()
const scroller = ref<HTMLElement>()
const content = ref<HTMLElement>()
const nearBottom = ref(true)
let observer: ResizeObserver | undefined
let scrollRevision = 0
let anchor: { height: number; top: number } | null = null
function older() {
  if (scroller.value) anchor = { height: scroller.value.scrollHeight, top: scroller.value.scrollTop }
  nearBottom.value = false
  emit('load-older')
}
watch(() => props.loadingHistory, async loading => {
  if (loading || !anchor) return
  await nextTick()
  if (scroller.value) scroller.value.scrollTop = anchor.top + scroller.value.scrollHeight - anchor.height
  anchor = null
})
function onScroll() {
  const element = scroller.value
  if (element) nearBottom.value = element.scrollHeight - element.scrollTop - element.clientHeight < 72
  scrollRevision += 1
}
function scrollToBottom() {
  const element = scroller.value
  if (element) element.scrollTop = element.scrollHeight
  nearBottom.value = true
}
watch(() => props.conversation?.id, async () => {
  nearBottom.value = true
  await nextTick()
  scrollToBottom()
}, { immediate: true })
watch(() => props.conversation?.messages.length, async () => {
  const follow = nearBottom.value
  const revision = scrollRevision
  await nextTick()
  if (follow && revision === scrollRevision) scrollToBottom()
})
onMounted(() => {
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(() => { if (nearBottom.value) scrollToBottom() })
    if (content.value) observer.observe(content.value)
    if (scroller.value) observer.observe(scroller.value)
  }
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div class="chat-region">
    <div ref="scroller" class="chat-scroller" tabindex="0" aria-label="聊天消息" @scroll="onScroll">
      <div ref="content" class="chat-content">
        <button v-if="hasMore" class="latest-button history-older" :disabled="loadingHistory" @click="older">{{ loadingHistory ? '正在加载…' : '加载更早消息' }}</button>
        <div v-if="!conversation?.messages.length" class="agent-welcome">
          <div class="welcome-icon"><ChatDotRound /></div>
          <div class="workspace-eyebrow">{{ config.label }} Agent</div>
          <h1>{{ config.title }}</h1>
          <p v-if="config.description">{{ config.description }}</p>
          <div class="suggestion-grid">
            <button v-for="(suggestion, index) in config.suggestions" :key="suggestion" :disabled="!ready"
              @click="$emit('suggestion', suggestion)">
              <span class="suggestion-number">0{{ index + 1 }}</span><span>{{ suggestion }}</span><Right />
            </button>
          </div>
        </div>
        <div v-else class="message-list" aria-live="polite" aria-relevant="additions">
          <AgentMessageView v-for="(message, index) in conversation.messages" :key="message.id" :message="message" :label="config.label"
            :retry-enabled="retryEnabled && conversation.messages.slice(index + 1).every(item => item.role !== 'user')" @retry="$emit('retry', $event)"
            @preview="emit('preview', $event)">
            <template #result><slot name="message-result" :message="message" /></template>
          </AgentMessageView>
          <slot name="live-answer" />
        </div>
      </div>
    </div>
    <button v-if="conversation?.messages.length && !nearBottom" class="latest-button" @click="scrollToBottom"><Bottom />回到最新消息</button>
  </div>
</template>

<style scoped>
.chat-region { flex: 1; min-height: 0; position: relative; }
.chat-scroller { height: 100%; overflow-y: auto; overscroll-behavior: contain; scrollbar-gutter: stable; }
.chat-content { min-height: 100%; display: flex; flex-direction: column; }
.history-older { position: static !important; transform: none !important; margin: 12px auto; }
.agent-welcome { width: 100%; max-width: 800px; padding: 46px 32px 36px; margin: auto; text-align: center; }
.welcome-icon { display: flex; align-items: center; justify-content: center; width: 64px; height: 64px; margin: 0 auto 20px; border: 1px solid var(--meta-primary-dim); border-radius: 20px; background: var(--meta-bg-panel); box-shadow: 0 0 32px rgba(0, 170, 255, .15); color: var(--meta-primary); }
.welcome-icon svg { width: 30px; height: 30px; }
.workspace-eyebrow { font-size: 12px; letter-spacing: 2px; color: var(--meta-primary); margin-bottom: 12px; }
h1 { font-size: clamp(22px, 2vw, 30px); font-weight: 600; letter-spacing: 2px; margin-bottom: 16px; }
p { color: var(--meta-text-sub); font-size: 14px; line-height: 1.8; }
.suggestion-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 34px 0 18px; }
.suggestion-grid button { display: flex; align-items: center; text-align: left; gap: 12px; padding: 20px 16px; border: 1px solid var(--meta-primary-dim); border-radius: 10px; background: rgba(0, 57, 132, .35); color: var(--meta-text-main); font-size: 13px; line-height: 1.5; }
.suggestion-grid button:hover { border-color: var(--meta-border); background: var(--meta-bg-panel-hover); }
.suggestion-grid svg { margin-left: auto; flex-shrink: 0; opacity: .65; }
.suggestion-number { font-size: 11px; color: var(--meta-primary); opacity: .8; }
.agent-welcome small { font-size: 11px; color: var(--meta-text-sub); opacity: .8; }
.message-list { padding: 32px 28px 4px; }
.latest-button { position: absolute; bottom: 12px; left: 50%; transform: translateX(-50%); display: flex; gap: 6px; align-items: center; background: rgba(0, 54, 114, .98); color: var(--meta-text-main); border: 1px solid var(--meta-border); padding: 8px 12px; border-radius: 20px; box-shadow: 0 4px 12px rgba(0, 20, 60, .3); white-space: nowrap; }
@media (max-width: 600px) { .agent-welcome { padding: 28px 16px; } .suggestion-grid { grid-template-columns: 1fr; margin-top: 22px; } .suggestion-grid button { padding: 14px; } .message-list { padding: 22px 12px 0; } }
</style>
