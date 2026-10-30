<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { Fold, Expand, ChatDotRound } from '@element-plus/icons-vue'
import AgentSidebar from './AgentSidebar.vue'
import AgentWorkspaceSwitch from './AgentWorkspaceSwitch.vue'
import AgentChat from './AgentChat.vue'
import AgentComposer from './AgentComposer.vue'
import type { AgentConversation, AgentWorkspaceConfig } from '../../../types/agent'
import './agent.css'
const props = withDefaults(defineProps<{
  config: AgentWorkspaceConfig
  conversations: AgentConversation[]
  conversation: AgentConversation | null
  currentId: string | null
  draft: string
  ready: boolean
  storageNotice: string
  modelStatus?: string
  pending?: boolean
  requestError?: string
  retryMessageId?: string
  remote?: boolean
  sending?: boolean
  sendEnabled?: boolean
  connected?: boolean
  error?: string
}>(), { sendEnabled: true })
const emit = defineEmits<{
  (event: 'new-conversation'): void
  (event: 'select', id: string): void
  (event: 'rename', id: string, title: string): void
  (event: 'delete', id: string): void
  (event: 'update:draft', value: string): void
  (event: 'send'): void
  (event: 'retry', id: string): void
  (event: 'refresh'): void
}>()
const remoteChat = computed(() => props.config.workspace === 'inspection' &&
  !!props.modelStatus && props.modelStatus !== 'not-connected')
const collapsed = ref(window.matchMedia('(max-width: 900px)').matches)
const composer = ref<InstanceType<typeof AgentComposer>>()
function closeOnSmallScreen() {
  if (window.matchMedia('(max-width: 900px)').matches) collapsed.value = true
}
function select(id: string) { emit('select', id); closeOnSmallScreen() }
function newConversation() { emit('new-conversation'); closeOnSmallScreen() }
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
      @new-conversation="newConversation" @select="select" @rename="rename" @delete="remove" />
    <div class="workbench-main">
      <header class="workbench-header">
        <button class="icon-button sidebar-toggle" :aria-label="collapsed ? '展开会话侧边栏' : '折叠会话侧边栏'"
          :aria-expanded="!collapsed" aria-controls="agent-sidebar" :title="collapsed ? '展开侧边栏' : '折叠侧边栏'" @click="collapsed = !collapsed">
          <Expand v-if="collapsed" /><Fold v-else />
        </button>
        <AgentWorkspaceSwitch :workspace="config.workspace" />
        <span v-if="remote" class="model-status" :class="{ connected }" :title="modelStatus"><span></span>{{ modelStatus || '模型待接入' }}</span>
      </header>
      <div class="session-heading"><ChatDotRound /><span>{{ conversation?.title || '新对话' }}</span></div>
      <p v-if="!ready" class="workbench-notice" role="status">正在恢复当前用户的本地会话…</p>
      <p v-if="storageNotice" class="workbench-notice warning" role="status">{{ storageNotice }}</p>
      <p v-if="error" class="workbench-notice warning" role="alert">{{ error }} <button v-if="remote && !sending" class="retry-service" @click="emit('refresh')">重新检查服务</button></p>
      <AgentChat :config="config" :conversation="conversation" :ready="ready" :retry-enabled="remote && sendEnabled"
        @retry="emit('retry', $event)" @suggestion="composer?.fillPrompt($event)" />
      <p v-if="requestError" class="workbench-notice warning" role="alert">
        {{ requestError }}
        <button v-if="retryMessageId" type="button" :disabled="pending" @click="emit('retry', retryMessageId)">重试最后一条消息</button>
      </p>
      <AgentComposer ref="composer" :model-value="draft" :ready="ready && sendEnabled" :attachment-label="config.attachmentLabel"
        :remote-chat="remoteChat" :pending="pending"
        :remote="remote" :sending="sending"
        @update:model-value="emit('update:draft', $event)" @send="emit('send')" />
    </div>
  </section>
</template>
