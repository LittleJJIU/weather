<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { Fold, Expand, ChatDotRound } from '@element-plus/icons-vue'
import AgentSidebar from './AgentSidebar.vue'
import AgentWorkspaceSwitch from './AgentWorkspaceSwitch.vue'
import AgentChat from './AgentChat.vue'
import AgentComposer from './AgentComposer.vue'
import type { AgentAttachment, AgentConversation, AgentMediaPreview, AgentWorkspaceConfig } from '../../../types/agent'
import './agent.css'
const props = withDefaults(defineProps<{
  config: AgentWorkspaceConfig
  conversations: AgentConversation[]
  conversation: AgentConversation | null
  currentId: string | null
  draft: string
  ready: boolean
  storageNotice: string
  storageNoticeDismissible?: boolean
  modelStatus?: string
  remote: boolean
  sending: boolean
  placeholder: string
  sendEnabled?: boolean
  refreshEnabled?: boolean
  connected?: boolean
  error?: string
  serverHistory?: boolean
  hasMoreConversations?: boolean
  hasMoreMessages?: boolean
  loadingHistory?: boolean
  loadingList?: boolean
  retryEnabled?: boolean
  sendBlocked?: boolean
  refreshLabel?: string
  attachments?: AgentAttachment[]
  attachmentsEnabled?: boolean
  attachmentAccept?: string
  uploading?: boolean
  attachmentHint?: string
}>(), { sendEnabled: true, refreshEnabled: false, retryEnabled: undefined })
const emit = defineEmits<{
  (event: 'new-conversation'): void
  (event: 'select', id: string): void
  (event: 'rename', id: string, title: string): void
  (event: 'delete', id: string): void
  (event: 'update:draft', value: string): void
  (event: 'send'): void
  (event: 'retry', id: string): void
  (event: 'refresh'): void
  (event: 'load-more'): void
  (event: 'load-older'): void
  (event: 'dismiss-storage-notice'): void
  (event: 'upload', files: File[]): void
  (event: 'remove-attachment', id: string): void
  (event: 'preview', value: AgentMediaPreview): void
}>()
const canSubmit = computed(() => props.ready && props.sendEnabled && !props.sending && !props.sendBlocked)
const canRetry = computed(() => props.ready && (props.retryEnabled ?? props.sendEnabled) && !props.sending)
const collapsed = ref(window.matchMedia('(max-width: 900px)').matches)
const composer = ref<InstanceType<typeof AgentComposer>>()
function closeOnSmallScreen() {
  if (window.matchMedia('(max-width: 900px)').matches) collapsed.value = true
}
function select(id: string) { emit('select', id); closeOnSmallScreen() }
function newConversation() { emit('new-conversation'); closeOnSmallScreen() }
function send() { if (canSubmit.value) emit('send') }
function retry(id: string) { if (props.remote && canRetry.value) emit('retry', id) }
function refresh() { if (props.ready && !props.sending && !props.uploading) emit('refresh') }
async function rename(conversation: AgentConversation) {
  const workspace = props.config.workspace
  try {
    const { value } = await ElMessageBox.prompt('请输入会话名称（最多 80 字）', '重命名会话', {
      customClass: 'agent-session-dialog', modalClass: 'agent-session-overlay',
      inputValue: conversation.title,
      inputValidator: value => !!value?.trim() && value.trim().length <= 80 || '请输入 1–80 字的会话名称',
      confirmButtonText: '保存', cancelButtonText: '取消',
    })
    if (workspace === props.config.workspace) emit('rename', conversation.id, value)
  } catch { /* User cancelled the dialog. */ }
}
async function remove(conversation: AgentConversation) {
  const workspace = props.config.workspace
  try {
    await ElMessageBox.confirm('删除后无法恢复该会话及消息，是否继续？', '删除会话', {
      customClass: 'agent-session-dialog', modalClass: 'agent-session-overlay',
      confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning',
    })
    if (workspace === props.config.workspace) emit('delete', conversation.id)
  } catch { /* User cancelled the dialog. */ }
}
</script>

<template>
  <section class="agent-workbench" :aria-label="config.title">
    <button v-if="!collapsed" class="sidebar-scrim" aria-label="关闭会话侧边栏" @click="collapsed = true"></button>
    <AgentSidebar v-if="!collapsed" :label="config.label" :conversations="conversations" :current-id="currentId" :ready="ready"
      :server-history="serverHistory" :has-more="hasMoreConversations" :loading="loadingList" @load-more="emit('load-more')"
      @new-conversation="newConversation" @select="select" @rename="rename" @delete="remove" />
    <div class="workbench-main">
      <header class="workbench-header">
        <button class="icon-button sidebar-toggle" :aria-label="collapsed ? '展开会话侧边栏' : '折叠会话侧边栏'"
          :aria-expanded="!collapsed" aria-controls="agent-sidebar" :title="collapsed ? '展开侧边栏' : '折叠侧边栏'" @click="collapsed = !collapsed">
          <Expand v-if="collapsed" /><Fold v-else />
        </button>
        <AgentWorkspaceSwitch :workspace="config.workspace" />
        <slot name="header-actions" />
        <span v-if="modelStatus" class="model-status" :class="{ connected }" :title="modelStatus"><span></span>{{ modelStatus }}</span>
      </header>
      <div class="session-heading"><ChatDotRound /><span>{{ conversation?.title || '新对话' }}</span></div>
      <p v-if="!ready" class="workbench-notice" role="status">{{ serverHistory ? '正在读取当前用户的服务器会话…' : '正在恢复当前用户的本地会话…' }}</p>
      <p v-if="storageNotice" class="workbench-notice warning" role="status">
        {{ storageNotice }}
        <button v-if="storageNoticeDismissible" type="button" class="retry-service" @click="emit('dismiss-storage-notice')">不再提醒</button>
      </p>
      <p v-if="error" class="workbench-notice warning" role="alert">
        {{ error }}
        <button v-if="refreshEnabled" class="retry-service" :disabled="!ready || sending || uploading" @click="refresh">{{ refreshLabel || '重新检查服务' }}</button>
      </p>
      <AgentChat :config="config" :conversation="conversation" :ready="ready" :retry-enabled="remote && canRetry"
        :has-more="hasMoreMessages" :loading-history="loadingHistory" @load-older="emit('load-older')"
        @retry="retry" @suggestion="composer?.fillPrompt($event)" @preview="emit('preview', $event)">
        <template #message-result="scope"><slot name="message-result" v-bind="scope" /></template>
        <template #live-answer><slot name="live-answer" /></template>
      </AgentChat>
      <AgentComposer ref="composer" :model-value="draft" :ready="ready && sendEnabled" :attachment-label="config.attachmentLabel"
        :submit-disabled="sendBlocked"
        :remote="remote" :sending="sending" :placeholder="placeholder"
        :attachments="attachments" :attachments-enabled="attachmentsEnabled" :attachment-accept="attachmentAccept" :uploading="uploading"
        :attachment-hint="attachmentHint"
        @upload="emit('upload', $event)" @remove-attachment="emit('remove-attachment', $event)" @preview="emit('preview', $event)"
        @update:model-value="emit('update:draft', $event)" @send="send" />
    </div>
  </section>
</template>
