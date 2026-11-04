import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { createConversationState } from './conversationState'
import { useAuthStore } from '../auth'
import { chatTraffic, getTrafficAgentStatus, getTrafficReviewDraft, uploadTrafficAttachment, trafficErrorMessage } from '../../api/agent/traffic'
import type { TrafficAgentStatus } from '../../api/agent/traffic'
import type { AgentConversation, AgentMessage } from '../../types/agent'

export const useTrafficAgentStore = defineStore('agent-traffic', () => {
  const state = createConversationState('traffic')
  const auth = useAuthStore()
  const status = ref<TrafficAgentStatus | null>(null)
  const busy = ref(false)
  const preparing = ref(false)
  const error = ref('')
  const connected = ref(false)
  let epoch = 0
  let controller: AbortController | null = null

  watch([() => auth.sessionKey, state.userId], () => {
    epoch += 1
    controller?.abort()
    controller = null
    busy.value = false
    preparing.value = false
    connected.value = false
    status.value = null
    error.value = ''
  }, { flush: 'sync' })

  const canSend = computed(() => state.ready.value && !!state.userId.value && !!status.value?.enabled && !busy.value && !preparing.value)
  const mediaAccept = computed(() => status.value?.attachments?.accept || '.mp4,.mov,.m4v,.webm,.jpg,.jpeg,.png,.webp,.txt,.md,.csv,.json')
  const modelStatus = computed(() => busy.value ? '正在分析…' : status.value?.enabled
    ? `${status.value.model} · ${connected.value ? '已连接' : '已配置'}`
    : status.value ? '模型未启用' : '服务未就绪')

  async function initialize() {
    await state.initialize()
    if (!state.userId.value) { error.value = '无法确认登录身份，请重新登录后重试。'; return }
    const identity = epoch
    const checking = new AbortController()
    try {
      const value = await getTrafficAgentStatus(checking.signal)
      if (epoch === identity) { status.value = value; error.value = '' }
    } catch (cause) {
      if (epoch === identity) error.value = trafficErrorMessage(cause)
    }
  }

  async function submit(conversation: AgentConversation, message: AgentMessage) {
    if (!canSend.value) return
    const identity = epoch
    const abort = new AbortController()
    controller = abort
    busy.value = true
    error.value = ''
    message.status = 'pending'
    message.error = undefined
    state.persist()
    const index = conversation.messages.findIndex(item => item.id === message.id)
    const history = conversation.messages.slice(0, index)
      .filter(item => (item.role === 'user' || item.role === 'assistant') && item.status === 'completed')
      .slice(-12).map(item => ({ role: item.role as 'user' | 'assistant', content: item.content.slice(0, 4000) }))
    while (history.reduce((sum, item) => sum + item.content.length, 0) > 16000) history.splice(0, 2)
    const stillPresent = () => identity === epoch && state.conversations.value.some(item => item.id === conversation.id)
    try {
      const response = await chatTraffic({
        workspace: 'traffic', conversationId: conversation.backendConversationId,
        clientRequestId: message.clientRequestId!, message: message.content, history,
        ...(message.attachments?.length ? { attachmentIds: message.attachments.map(item => item.id) } : {}),
      }, abort.signal, message.attachments?.length ? status.value?.reviewTimeoutSeconds ?? 600 : status.value?.timeoutSeconds)
      if (!stillPresent()) return
      if (response.requestId !== message.clientRequestId || typeof response.message !== 'string' || !response.message.trim()) {
        throw new Error('Invalid Traffic response')
      }
      message.status = 'completed'
      conversation.backendConversationId = response.conversationId
      conversation.messages.push({
        id: `${message.id}-reply`, role: 'assistant', type: 'text', content: response.message,
        createdAt: Date.now(), status: 'completed',
        warning: response.warning || (response.truncated ? '回答达到输出上限，内容可能不完整。' : undefined),
        metadata: { model: response.model, toolsUsed: response.toolsUsed, latencyMs: response.latencyMs },
        evidence: response.evidence,
      })
      connected.value = true
    } catch (cause) {
      if (!stillPresent()) return
      message.status = 'error'
      message.error = trafficErrorMessage(cause)
      error.value = message.error
      connected.value = false
    } finally {
      if (stillPresent()) {
        conversation.updatedAt = Date.now()
        state.conversations.value.sort((a, b) => b.updatedAt - a.updatedAt)
        state.persist()
      }
      if (identity === epoch) { busy.value = false; controller = null }
    }
  }

  async function prepareReview(eventId: string) {
    if (!canSend.value || !/^[1-9][0-9]{0,9}$/.test(eventId)) return false
    const identity = epoch
    const conversationId = state.currentId.value
    const abort = new AbortController()
    controller = abort
    preparing.value = true
    error.value = ''
    try {
      const result = await getTrafficReviewDraft(eventId, abort.signal)
      if (identity !== epoch || state.currentId.value !== conversationId) return false
      state.createDraftConversation(`事件 #${eventId} 智能复核`)
      state.setDraft(result.prompt)
      state.setAttachments([result.attachment])
      return true
    } catch (cause) {
      if (identity === epoch) error.value = trafficErrorMessage(cause)
      return false
    } finally {
      if (identity === epoch) { preparing.value = false; controller = null }
    }
  }

  async function uploadFiles(files: File[]) {
    if (!canSend.value || !files.length) return
    const limit = status.value?.attachments?.maxFiles ?? 3
    const maxBytes = status.value?.attachments?.maxFileBytes ?? 200 * 1024 * 1024
    if (state.draftAttachments.value.length + files.length > limit) { error.value = `每条消息最多 ${limit} 个附件。`; return }
    if (files.some(file => file.size > maxBytes)) { error.value = `单个附件最多 ${Math.floor(maxBytes / 1024 / 1024)} MB。`; return }
    const identity = epoch
    const conversationId = state.currentId.value
    const abort = new AbortController()
    controller = abort
    preparing.value = true
    error.value = ''
    try {
      for (const file of files) {
        const attachment = await uploadTrafficAttachment(file, abort.signal)
        if (identity !== epoch || state.currentId.value !== conversationId) return
        state.setAttachments([...state.draftAttachments.value, attachment])
      }
      if (!state.draft.value.trim()) state.setDraft('请分析附件中的交通情况，列出可见证据、疑点和需要人工核对的内容。')
    } catch (cause) {
      if (identity === epoch && state.currentId.value === conversationId) error.value = trafficErrorMessage(cause)
    } finally {
      if (identity === epoch) { preparing.value = false; controller = null }
    }
  }

  function removeAttachment(id: string) {
    if (!busy.value && !preparing.value) state.setAttachments(state.draftAttachments.value.filter(item => item.id !== id))
  }

  async function sendMessage() {
    if (!canSend.value) return
    if (state.draft.value.trim().length > 4000) { error.value = '单条问题最多 4000 字，请缩短后发送。'; return }
    const local = state.sendLocalMessage()
    if (local) await submit(local.conversation, local.message)
  }

  async function retryMessage(id: string) {
    const conversation = state.currentConversation.value
    const message = conversation?.messages.find(item => item.id === id && item.role === 'user' && item.status === 'error')
    if (conversation && message && canSend.value) await submit(conversation, message)
  }

  return { ...state, initialize, sendMessage, retryMessage, busy, preparing, error, canSend, modelStatus, connected,
    prepareReview, uploadFiles, removeAttachment, mediaAccept }
})
