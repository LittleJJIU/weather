import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { createConversationState } from './conversationState'
import { useAuthStore } from '../auth'
import { chatTraffic, getTrafficAgentStatus, trafficErrorMessage } from '../../api/agent/traffic'
import type { TrafficAgentStatus } from '../../api/agent/traffic'
import type { AgentConversation, AgentMessage } from '../../types/agent'

export const useTrafficAgentStore = defineStore('agent-traffic', () => {
  const state = createConversationState('traffic')
  const auth = useAuthStore()
  const status = ref<TrafficAgentStatus | null>(null)
  const busy = ref(false)
  const error = ref('')
  const connected = ref(false)
  let epoch = 0
  let controller: AbortController | null = null

  watch([() => auth.token, state.userId], () => {
    epoch += 1
    controller?.abort()
    controller = null
    busy.value = false
    connected.value = false
    status.value = null
    error.value = ''
  }, { flush: 'sync' })

  const canSend = computed(() => state.ready.value && !!state.userId.value && !!status.value?.enabled && !busy.value)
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
      }, abort.signal, status.value?.timeoutSeconds)
      if (!stillPresent()) return
      if (response.requestId !== message.clientRequestId || typeof response.message !== 'string' || !response.message.trim()) {
        throw new Error('Invalid Traffic response')
      }
      message.status = 'completed'
      conversation.backendConversationId = response.conversationId
      conversation.messages.push({
        id: `${message.id}-reply`, role: 'assistant', type: 'text', content: response.message,
        createdAt: Date.now(), status: 'completed',
        warning: response.truncated ? response.warning || '回答达到输出上限，内容可能不完整。' : undefined,
        metadata: { model: response.model, toolsUsed: response.toolsUsed, latencyMs: response.latencyMs },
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

  return { ...state, initialize, sendMessage, retryMessage, busy, error, canSend, modelStatus, connected }
})
