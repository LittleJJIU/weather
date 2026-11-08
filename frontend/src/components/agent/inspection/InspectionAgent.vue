<script setup lang="ts">
import { onMounted, ref } from 'vue'
import type { AgentMediaPreview } from '../../../types/agent'
import InspectionAttachmentPreview from './InspectionAttachmentPreview.vue'
import { storeToRefs } from 'pinia'
import AgentWorkbench from '../shared/AgentWorkbench.vue'
import { inspectionConfig } from './inspectionConfig'
import { useInspectionAgentStore } from '../../../store/agent/inspection'

const store = useInspectionAgentStore()
const { historyConversations, currentConversation, currentId, draft, ready, storageNotice, storageNoticeDismissible,
  pending, requestError, userId, hasMoreConversations, hasMoreMessages, loading, listing, canSend } = storeToRefs(store)
const { attachments, uploading, attachmentFailure, failedUploads } = storeToRefs(store)
const preview = ref<AgentMediaPreview | null>(null)
onMounted(() => { void store.initialize() })
</script>

<template>
  <div class="inspection-agent-page">
  <AgentWorkbench :config="inspectionConfig" :conversations="historyConversations"
    :conversation="currentConversation" :current-id="currentId" :draft="draft"
    :ready="ready" :storage-notice="storageNotice"
    :storage-notice-dismissible="storageNoticeDismissible" @dismiss-storage-notice="store.dismissStorageNotice"
    remote :sending="pending" :send-enabled="!!userId" :error="requestError"
    server-history :has-more-conversations="hasMoreConversations" :has-more-messages="hasMoreMessages"
    :loading-history="loading" :loading-list="listing" :send-blocked="!canSend && !pending"
    :retry-enabled="!!userId && !loading"
    attachments-enabled :attachments="attachments" :uploading="uploading"
    attachment-hint="附件只用于本次消息或授权会话。视频仅存储，图片分割结果不会自动写入告警。"
    attachment-accept=".jpg,.jpeg,.png,.webp,.pdf,.txt,.md,.json,.csv,.docx,.xlsx,.mp4,.mov,.webm,.m4v"
    @upload="store.uploadAttachments" @remove-attachment="store.removeAttachment" @preview="preview = $event"
    refresh-enabled refresh-label="重新加载会话" @refresh="store.refresh"
    @load-more="store.loadMoreConversations()" @load-older="store.loadOlderMessages()"
    placeholder="输入你的问题，与巡检辅助智能体对话…"
    @new-conversation="store.newConversation()" @select="store.selectConversation"
    @rename="store.renameConversation" @delete="store.deleteConversation"
    @update:draft="store.setDraft" @send="store.sendMessage" @retry="store.retryMessage" />
  <p v-if="attachmentFailure" role="alert">{{ attachmentFailure }}
    <button v-if="failedUploads.length" type="button" :disabled="uploading" @click="store.retryUploads">重试上传</button>
  </p>
  <InspectionAttachmentPreview v-if="preview" :selection="preview" @close="preview = null" @changed="store.refresh"
    @deleted="store.forgetAttachment" @attach="store.attachExisting" />
  </div>
</template>

<style scoped>
.inspection-agent-page { display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; width: 100%; height: 100%; }
.inspection-agent-page > .agent-workbench { flex: 1; min-height: 0; }
.inspection-agent-page > p { margin: 4px 24px; color: var(--meta-text-sub); }
</style>
