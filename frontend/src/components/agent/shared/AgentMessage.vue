<script setup lang="ts">
import { User, ChatDotRound } from '@element-plus/icons-vue'
import type { AgentMessage } from '../../../types/agent'
defineProps<{ message: AgentMessage; label: string; retryEnabled?: boolean }>()
defineEmits<{ (event: 'retry', id: string): void }>()
const time = (timestamp: number) => new Date(timestamp).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
</script>

<template>
  <article class="agent-message" :class="message.role">
    <div class="message-avatar"><User v-if="message.role === 'user'" /><ChatDotRound v-else /></div>
    <div class="message-body">
      <div class="message-heading"><span>{{ message.role === 'user' ? '你' : message.role === 'system' ? '系统' : `${label} Agent` }}</span><time :datetime="new Date(message.createdAt).toISOString()">{{ time(message.createdAt) }}</time></div>
      <div class="message-bubble">{{ message.type && message.type !== 'text' ? '此消息类型待接入' : message.content }}</div>
      <small v-if="message.status === 'local'" class="message-state">仅本地保存 · 未发送至模型</small>
      <small v-else-if="message.status === 'pending'" class="message-state">等待响应</small>
      <small v-else-if="message.status === 'error'" class="message-state error">{{ message.error || '请求失败' }}
        <button v-if="retryEnabled && message.role === 'user'" class="retry-button" @click="$emit('retry', message.id)">重试</button>
      </small>
      <small v-else-if="message.status === 'unknown' || message.status === 'failed'" class="message-state error">
        {{ message.error || (message.status === 'unknown' ? '结果尚未确认' : '执行已失败') }}
        <button v-if="retryEnabled && message.role === 'user'" class="retry-button" @click="$emit('retry', message.id)">
          {{ message.status === 'unknown' ? '恢复结果' : '重新执行（新请求）' }}
        </button>
      </small>
      <small v-if="message.warning" class="message-state error">{{ message.warning }}</small>
    </div>
  </article>
</template>

<style scoped>
.agent-message { display: flex; gap: 12px; margin: 0 auto 28px; max-width: 880px; }
.message-avatar { display: flex; align-items: center; justify-content: center; width: 32px; height: 32px; flex-shrink: 0; border-radius: 9px; background: var(--meta-primary-dim); color: var(--meta-primary); }
.message-body { min-width: 0; max-width: min(80%, 740px); }
.message-heading { display: flex; align-items: center; gap: 12px; font-size: 12px; margin: 2px 0 9px; color: var(--meta-text-sub); }
time { font-size: 11px; opacity: .75; }
.message-bubble { padding: 14px 18px; line-height: 1.85; font-size: 14px; white-space: pre-wrap; overflow-wrap: anywhere; background: rgba(5, 45, 98, .65); border: 1px solid rgba(130, 210, 255, .18); border-radius: 0 12px 12px 12px; }
.user { flex-direction: row-reverse; }
.user .message-avatar { background: rgba(55, 160, 255, .35); color: var(--meta-text-main); }
.user .message-heading { justify-content: flex-end; }
.user .message-bubble { border-radius: 12px 0 12px 12px; background: rgba(25, 113, 199, .55); }
.message-state { display: block; color: var(--meta-text-sub); opacity: .8; font-size: 11px; margin-top: 8px; }
.user .message-state { text-align: right; }
.error { color: var(--meta-accent-warning); }
.retry-button { margin-left: 8px; padding: 3px 8px; color: inherit; background: transparent; border: 1px solid currentColor; border-radius: 4px; cursor: pointer; }
@media (max-width: 600px) { .message-body { max-width: calc(100% - 44px); } .message-bubble { padding: 12px; } }
</style>
