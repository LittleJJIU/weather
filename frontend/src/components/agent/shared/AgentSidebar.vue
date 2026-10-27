<script setup lang="ts">
import { Plus, ChatDotRound, EditPen, Delete } from '@element-plus/icons-vue'
import type { AgentConversation } from '../../../types/agent'
defineProps<{ label: string; conversations: AgentConversation[]; currentId: string | null; ready: boolean }>()
defineEmits<{
  (event: 'new-conversation'): void
  (event: 'select', id: string): void
  (event: 'rename', conversation: AgentConversation): void
  (event: 'delete', conversation: AgentConversation): void
}>()
const formatDate = (timestamp: number) => new Date(timestamp).toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
</script>

<template>
  <aside id="agent-sidebar" class="agent-sidebar" :aria-label="`${label} 历史会话`">
    <div class="sidebar-heading"><span>会话空间</span><small>{{ label }}</small></div>
    <button class="new-conversation" :disabled="!ready" @click="$emit('new-conversation')"><Plus />新建对话</button>
    <div class="history-label">历史会话 <span>{{ conversations.length }}</span></div>
    <div class="conversation-list">
      <div v-for="conversation in conversations" :key="conversation.id" class="conversation-row"
        :class="{ active: currentId === conversation.id }">
        <button class="conversation-select" :title="conversation.title" :aria-current="currentId === conversation.id ? 'true' : undefined"
          @click="$emit('select', conversation.id)">
          <ChatDotRound /><span><strong>{{ conversation.title }}</strong><small>{{ formatDate(conversation.updatedAt) }} · {{ conversation.messages.length }} 条消息</small></span>
        </button>
        <div class="conversation-actions">
          <button class="icon-button" :aria-label="`重命名：${conversation.title}`" title="重命名" @click="$emit('rename', conversation)"><EditPen /></button>
          <button class="icon-button" :aria-label="`删除：${conversation.title}`" title="删除" @click="$emit('delete', conversation)"><Delete /></button>
        </div>
      </div>
      <p v-if="!conversations.length" class="history-empty">暂无历史会话<br>第一条消息将在本地创建会话</p>
    </div>
    <div class="sidebar-footer"><span class="local-dot"></span>本地会话 · 当前浏览器保存</div>
  </aside>
</template>

<style scoped>
.agent-sidebar { width: 256px; flex-shrink: 0; min-height: 0; display: flex; flex-direction: column; padding: 24px 14px 16px; background: rgba(0, 28, 76, .5); border-right: 1px solid var(--meta-primary-dim); }
.sidebar-heading { display: flex; justify-content: space-between; align-items: center; padding: 0 6px 20px; font-weight: 600; }
.sidebar-heading small { color: var(--meta-text-sub); font-size: 11px; letter-spacing: 1px; font-weight: 400; }
.new-conversation { display: flex; gap: 10px; justify-content: center; align-items: center; padding: 12px; border: 1px solid var(--meta-border); border-radius: 8px; background: var(--meta-bg-panel); color: var(--meta-text-main); }
.history-label { display: flex; justify-content: space-between; padding: 28px 6px 12px; color: var(--meta-text-sub); font-size: 12px; }
.conversation-list { flex: 1; overflow-y: auto; min-height: 0; }
.conversation-row { padding: 4px; margin-bottom: 6px; border-radius: 8px; border: 1px solid transparent; }
.conversation-row:hover { background: rgba(30, 145, 230, .14); }
.conversation-row.active { background: rgba(0, 150, 240, .22); border-color: var(--meta-primary-dim); }
.conversation-select { display: flex; align-items: start; gap: 9px; width: 100%; padding: 7px 5px; color: var(--meta-text-main); text-align: left; background: none; border: none; }
.conversation-select svg { margin-top: 3px; color: var(--meta-primary); flex-shrink: 0; }
.conversation-select span { min-width: 0; }
.conversation-select strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; font-size: 13px; }
.conversation-select small { display: block; color: var(--meta-text-sub); font-size: 11px; margin-top: 7px; opacity: .8; }
.conversation-actions { display: flex; justify-content: end; gap: 4px; }
.conversation-actions .icon-button { width: 26px; height: 26px; padding: 5px; }
.history-empty { text-align: center; line-height: 2; padding: 28px 0; font-size: 12px; color: var(--meta-text-sub); }
.sidebar-footer { display: flex; gap: 8px; align-items: center; padding: 18px 6px 0; font-size: 11px; color: var(--meta-text-sub); }
.local-dot { width: 5px; height: 5px; border-radius: 50%; background: var(--meta-primary); }
@media (max-width: 900px) { .agent-sidebar { position: absolute; top: 74px; bottom: 0; left: 0; z-index: 5; background: rgba(0, 35, 88, .98); box-shadow: 12px 0 32px rgba(0, 15, 50, .4); } }
</style>
