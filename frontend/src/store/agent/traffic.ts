import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { createConversationState, makeId } from './conversationState'
import { useAuthStore } from '../auth'
import { chatTraffic, getTrafficAgentStatus, getTrafficReviewDraft, uploadTrafficAttachment, trafficErrorMessage } from '../../api/agent/traffic'
import type { TrafficAgentStatus, TrafficChatRequest, ReasoningMode } from '../../api/agent/traffic'
import { followTrafficPreview, waitForTrafficChat } from '../../api/agent/chatJobs'
import type { ChatJobStage, TrafficPreview } from '../../api/agent/chatJobs'
import type { AgentConversation, AgentMessage } from '../../types/agent'
import { getInvestigation, submitInvestigation, waitForInvestigation } from '../../api/agent/investigations'
import type { InvestigationRun } from '../../api/agent/investigations'
import { importTrafficConversation, listTrafficConversations, loadTrafficConversation, removeTrafficConversation,
  renameTrafficConversation, savedTrafficMessages, trafficAssistantMessage,
  trafficConversationPage } from '../../api/agent/trafficConversations'
import { recentTrafficBrowserFrames } from '../../utils/trafficBrowserEvidence'
import type { SituationWindow, SituationWindowInput } from '../../types/trafficSituation'

function windowScope(window: SituationWindow): SituationWindowInput {
  return { deviceId: window.device.id, start: window.start, end: window.end }
}

const progressText: Record<ChatJobStage, string> = {
  queued: '正在提交问答…', preparing: '正在读取问题…', model: '正在分析问题…',
  tools: '正在查询业务数据…', answer: '正在整理已查结果…', reconnecting: '正在恢复问答连接…',
  reviewing: '正在复核事件录像…', finished: '正在读取问答结果…',
}

export const useTrafficAgentStore = defineStore('agent-traffic', () => {
  const state = createConversationState('traffic')
  const auth = useAuthStore()
  const status = ref<TrafficAgentStatus | null>(null)
  const busy = ref(false)
  const preparing = ref(false)
  const error = ref('')
  const connected = ref(false)
  const stage = ref<ChatJobStage | null>(null)
  const reasoningMode = ref<ReasoningMode>('auto')
  const modeEnabled = computed(() => !!status.value?.reasoningModes?.length)
  const live = ref<(TrafficPreview & { conversationId: string }) | null>(null)
  const serverReady = ref(false)
  const hasMoreConversations = ref(false)
  const loadingList = ref(false)
  const loadingHistory = ref(false)
  const importing = ref(false)
  const previousPages = ref<Record<string, number | undefined>>({})
  let offset = 0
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
    stage.value = null
    live.value = null
    reasoningMode.value = 'auto'
    serverReady.value = false
    loadingList.value = false
    loadingHistory.value = false
    hasMoreConversations.value = false
    importing.value = false
    previousPages.value = {}
    offset = 0
  }, { flush: 'sync' })

  const canOperate = computed(() => state.ready.value && !!state.userId.value && !!status.value?.enabled &&
    (!status.value.serverConversations || serverReady.value) && !busy.value && !preparing.value)
  const canSend = computed(() => canOperate.value && !state.currentConversation.value?.localArchiveId)
  const hasMoreMessages = computed(() => !!state.currentId.value && previousPages.value[state.currentId.value] !== undefined)
  const importableHistory = computed(() => state.legacyConversations.value.filter(item =>
    !state.importedConversationIds.value.includes(item.id) &&
    item.messages.some(message => ['user', 'assistant'].includes(message.role) && message.content.trim())))
  const hasLocalHistory = computed(() => importableHistory.value.length > 0)
  const investigationsEnabled = computed(() => !!status.value?.investigationsEnabled)
  const canInvestigate = computed(() => investigationsEnabled.value && !!status.value?.enabled)
  const mediaAccept = computed(() => status.value?.attachments?.accept || '.mp4,.mov,.m4v,.webm,.jpg,.jpeg,.png,.webp,.txt,.md,.csv,.json')
  const modelStatus = computed(() => busy.value ? (stage.value ? progressText[stage.value] : '正在分析…') : status.value?.enabled
    ? `${status.value.model} · ${connected.value ? '已连接' : '已配置'}`
    : status.value ? '模型未启用' : '服务未就绪')

  async function initialize() {
    await state.initialize()
    if (!state.userId.value) { error.value = '无法确认登录身份，请重新登录后重试。'; return }
    const identity = epoch
    const checking = new AbortController()
    try {
      const value = await getTrafficAgentStatus(checking.signal)
      if (epoch !== identity) return
      status.value = value
      error.value = ''
      if (value.serverConversations) {
        state.activateServerMode()
        await refreshServerHistory(identity)
        if (epoch !== identity) return
        if (value.enabled && state.pendingSubmission.value && !busy.value) {
          await recoverUnconfirmedSubmission()
          if (epoch !== identity || busy.value) return
        }
      }
      if (value.chatJobsEnabled && value.enabled && !busy.value) {
        for (const conversation of state.conversations.value) {
          const message = conversation.messages.at(-1)
          if (message?.role === 'user' && message.status === 'pending' && message.chatJob) {
            void submit(conversation, message)
            break
          }
        }
      }
    } catch (cause) {
      if (epoch === identity) error.value = trafficErrorMessage(cause)
    }
  }

  async function recoverUnconfirmedSubmission() {
    const pending = state.pendingSubmission.value
    if (!pending) return
    const identity = epoch
    let conversation = state.conversations.value.find(item => item.id === pending.conversationId)
    if (conversation?.serverOwned) await loadServerHistory(conversation.id)
    if (identity !== epoch || !canOperate.value) return
    if (!conversation) {
      const createdAt = pending.message.createdAt
      state.conversations.value.unshift({ id: pending.conversationId, workspace: 'traffic', title: pending.title,
        createdAt, updatedAt: createdAt, messages: [] })
      conversation = state.conversations.value[0]
    }
    let message = conversation.messages.find(item => item.clientRequestId === pending.message.clientRequestId)
    if (message && message.status !== 'pending') {
      state.clearSubmission(pending.message.clientRequestId!)
      state.discardSentDraft(conversation.id, message.content)
      return
    }
    if (!message) {
      conversation.messages.push(pending.message)
      message = conversation.messages.at(-1)!
    }
    state.selectConversation(conversation.id)
    if (canSend.value) void submit(conversation, message)
  }

  function cacheSummary(summary: Pick<AgentConversation, 'id' | 'title' | 'createdAt' | 'updatedAt'>) {
    const existing = state.conversations.value.find(item => item.id === summary.id)
    if (existing) {
      Object.assign(existing, { id: summary.id, title: summary.title, createdAt: summary.createdAt,
        updatedAt: summary.updatedAt, serverOwned: true })
    } else {
      state.conversations.value.push({ id: summary.id, title: summary.title, createdAt: summary.createdAt,
        updatedAt: summary.updatedAt, workspace: 'traffic', messages: [], serverOwned: true })
    }
    state.conversations.value.sort((a, b) => b.updatedAt - a.updatedAt)
    return state.conversations.value.find(item => item.id === summary.id)!
  }

  async function refreshServerHistory(identity: number) {
    const desired = state.currentId.value ?? state.savedSelection.value
    const summaries = await listTrafficConversations()
    if (identity !== epoch) return
    offset = summaries.length
    hasMoreConversations.value = summaries.length === trafficConversationPage
    summaries.forEach(cacheSummary)
    if (desired && !state.conversations.value.some(item => item.id === desired && !item.serverOwned)) {
      try {
        await loadServerHistory(desired)
        if (identity === epoch) state.selectConversation(desired)
      } catch (cause) {
        if ((cause as { response?: { status?: number } })?.response?.status !== 404) throw cause
        if (identity === epoch) state.newConversation()
      }
    } else if (desired && identity === epoch) {
      state.selectConversation(desired)
    }
    if (identity === epoch) {
      serverReady.value = true
      state.persist()
    }
  }

  async function loadServerHistory(id: string, before?: number) {
    const identity = epoch
    loadingHistory.value = true
    try {
      const detail = await loadTrafficConversation(id, before)
      if (identity !== epoch) return
      const conversation = cacheSummary(detail)
      const page = savedTrafficMessages(detail.turns)
      if (before !== undefined) {
        const existing = new Set(conversation.messages.map(item => item.id))
        conversation.messages.unshift(...page.filter(item => !existing.has(item.id)))
      } else if (!busy.value || !conversation.messages.some(item => item.status === 'pending')) {
        conversation.messages = page
      }
      previousPages.value[id] = detail.nextBefore ?? undefined
      state.persist()
    } finally {
      if (identity === epoch) loadingHistory.value = false
    }
  }

  async function selectConversation(id: string) {
    state.selectConversation(id)
    if (!state.currentConversation.value?.serverOwned) return
    const identity = epoch
    try {
      await loadServerHistory(id)
      if (identity !== epoch || state.currentId.value !== id) return
      const conversation = state.currentConversation.value
      const last = conversation?.messages.at(-1)
      if (conversation && last?.role === 'user' && last.status === 'pending' && last.chatJob && canSend.value) {
        void submit(conversation, last)
      }
    } catch (cause) {
      if (identity === epoch) error.value = trafficErrorMessage(cause)
    }
  }

  async function loadMoreConversations() {
    if (!hasMoreConversations.value || loadingList.value) return
    const identity = epoch
    loadingList.value = true
    try {
      const page = await listTrafficConversations(offset)
      if (identity !== epoch) return
      offset += page.length
      hasMoreConversations.value = page.length === trafficConversationPage
      page.forEach(cacheSummary)
    } catch (cause) {
      if (identity === epoch) error.value = trafficErrorMessage(cause)
    } finally {
      if (identity === epoch) loadingList.value = false
    }
  }

  async function loadOlderMessages() {
    const id = state.currentId.value
    const before = id ? previousPages.value[id] : undefined
    if (!id || before === undefined || loadingHistory.value) return
    const identity = epoch
    try { await loadServerHistory(id, before) }
    catch (cause) { if (identity === epoch) error.value = trafficErrorMessage(cause) }
  }

  async function renameConversation(id: string, title: string) {
    if (!state.conversations.value.find(item => item.id === id)?.serverOwned) {
      state.renameConversation(id, title)
      return
    }
    const identity = epoch
    try {
      const result = await renameTrafficConversation(id, title.trim().slice(0, 80))
      if (identity === epoch) cacheSummary(result)
    } catch (cause) {
      if (identity === epoch) error.value = trafficErrorMessage(cause)
    }
  }

  async function deleteConversation(id: string) {
    const identity = epoch
    const target = state.conversations.value.find(item => item.id === id)
    if (state.serverMode.value && (target?.serverOwned || target?.messages.some(item => item.chatJob))) {
      try { await removeTrafficConversation(id) }
      catch (cause) { if (identity === epoch) error.value = trafficErrorMessage(cause); return }
    }
    if (identity === epoch) {
      state.deleteConversation(id)
      if (state.currentId.value && state.currentConversation.value?.serverOwned) void selectConversation(state.currentId.value)
    }
  }

  async function importLocalHistory() {
    if (!serverReady.value || importing.value) return
    const identity = epoch
    importing.value = true
    error.value = ''
    try {
      for (const conversation of importableHistory.value.slice()) {
        const saved = await importTrafficConversation(conversation)
        if (identity !== epoch) return
        cacheSummary(saved)
        state.importedConversationIds.value.push(conversation.id)
        state.persist()
      }
    } catch (cause) {
      if (identity === epoch) error.value = trafficErrorMessage(cause)
    } finally {
      if (identity === epoch) importing.value = false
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
    const resumeChat = message.chatJob === true
    if (!resumeChat && modeEnabled.value) message.reasoningMode = reasoningMode.value
    const requestId = message.clientRequestId ??= makeId()
    state.persist()
    const index = conversation.messages.findIndex(item => item.id === message.id)
    const previous = conversation.messages.slice(0, index)
      .filter(item => (item.role === 'user' || item.role === 'assistant') && item.status === 'completed')
      .slice(-12)
    const history = previous.map(item => ({ role: item.role as 'user' | 'assistant', content: item.content.slice(0, 4000) }))
    while (history.reduce((sum, item) => sum + item.content.length, 0) > 16000) history.splice(0, 2)
    const recentSituation = previous.slice(previous.length - history.length).filter(item => item.situations?.length).at(-1)
    const situationScopes = recentSituation?.situations?.map(card => ({
      primary: windowScope(card.primary),
      ...(card.comparison ? { comparison: windowScope(card.comparison) } : {}),
    }))
    const recentDiagnostic = previous.slice(previous.length - history.length)
      .filter(item => item.trafficDiagnostics?.some(report => report.cameras.length)).at(-1)
    const diagnosticDevices = [...new Set(recentDiagnostic?.trafficDiagnostics
      ?.flatMap(report => report.cameras.map(camera => camera.id)))].slice(0, 4)
    const diagnosticBrowserFrames = recentTrafficBrowserFrames(auth.sessionKey)
    const stillPresent = () => identity === epoch && state.conversations.value.some(item => item.id === conversation.id)
    const reportFailure = (description: string) => {
      message.status = 'error'
      message.error = description
      error.value = description
      connected.value = false
    }
    try {
      const attachment = message.attachments?.length === 1 ? message.attachments[0] : undefined
      const eventVideoId = attachment?.source === 'event' && attachment.kind === 'video' ? attachment.eventId : undefined
      let run: InvestigationRun | undefined
      if (!state.serverMode.value && message.investigationRunId) {
        run = await getInvestigation(message.investigationRunId, abort.signal)
      } else if (!state.serverMode.value && canInvestigate.value && eventVideoId) {
        run = await submitInvestigation({ clientRequestId: requestId, eventId: eventVideoId, question: message.content }, abort.signal)
      }
      if (!stillPresent()) return
      if (run) {
        message.investigationRunId = run.id
        state.persist()
        run = await waitForInvestigation(run, abort.signal)
        if (!stillPresent()) return
        if (!run.result) {
          message.clientRequestId = undefined
          message.investigationRunId = undefined
          reportFailure(run.error?.message ?? (run.status === 'cancelled' ? '本次复核已取消。' : '本次复核未生成结果。'))
          return
        }
      }
      const body: TrafficChatRequest = {
        workspace: 'traffic', conversationId: state.serverMode.value ? conversation.id : conversation.backendConversationId,
        clientRequestId: requestId, message: message.content,
        ...(message.reasoningMode && message.reasoningMode !== 'auto' ? { reasoningMode: message.reasoningMode } : {}),
        ...(state.serverMode.value
          ? { conversationTitle: conversation.title, messageId: message.id,
            ...(canInvestigate.value && eventVideoId ? { investigationEventId: eventVideoId } : {}) }
          : { history }),
        ...(message.attachments?.length ? { attachmentIds: message.attachments.map(item => item.id) } : {}),
        ...(!state.serverMode.value && !message.attachments?.length && situationScopes?.length ? { situationScopes } : {}),
        ...(!state.serverMode.value && !message.attachments?.length && diagnosticDevices.length ? { diagnosticDevices } : {}),
        ...(!message.attachments?.length && diagnosticBrowserFrames.length ? { diagnosticBrowserFrames } : {}),
      }
      const timeout = body.investigationEventId ? 45 * 60 :
        message.attachments?.length ? status.value?.reviewTimeoutSeconds ?? 600 : status.value?.timeoutSeconds ?? 300
      let response = run?.result
      if (!response && status.value?.chatJobsEnabled) {
        message.chatJob = true
        stage.value = 'queued'
        if (state.serverMode.value && (!conversation.serverOwned || !resumeChat)) state.rememberSubmission(conversation, message)
        else state.persist()
        response = await waitForTrafficChat(body, abort.signal, resumeChat, timeout, current => {
          if (stillPresent()) stage.value = current
        }, () => {
          if (stillPresent() && status.value?.streamEnabled) {
            void followTrafficPreview(requestId, abort.signal, value => {
              if (stillPresent() && !abort.signal.aborted && (value.steps.length || value.text)) {
                live.value = { ...value, conversationId: conversation.id }
              }
            }).catch(() => { if (stillPresent() && !abort.signal.aborted) live.value = null })
          }
          if (stillPresent() && state.serverMode.value) {
            conversation.serverOwned = true
            state.clearSubmission(requestId)
            state.discardSentDraft(conversation.id, message.content)
          }
        })
      }
      if (!response) response = await chatTraffic(body, abort.signal, timeout)
      if (!stillPresent()) return
      if (response.requestId !== requestId || typeof response.message !== 'string' || !response.message.trim()) {
        throw new Error('Invalid Traffic response')
      }
      message.status = 'completed'
      message.chatJob = undefined
      if (!run) conversation.backendConversationId = response.conversationId
      conversation.messages.push(trafficAssistantMessage(message.id, response, Date.now(), run))
      if (response.modelInvoked !== false) connected.value = true
    } catch (cause) {
      if (!stillPresent()) return
      const failure = (cause ?? {}) as { terminalChatJob?: boolean; detail?: { message?: string }; response?: { status?: number } }
      if (failure.terminalChatJob) {
        message.chatJob = undefined
        message.clientRequestId = undefined
        reportFailure(failure.detail?.message || '本次问答未完成，请稍后重试。')
      } else {
        if (failure.response?.status && [400, 401, 403, 409, 410, 422].includes(failure.response.status)) {
          state.clearSubmission(requestId)
        }
        reportFailure(trafficErrorMessage(cause))
      }
    } finally {
      if (stillPresent()) {
        conversation.updatedAt = Date.now()
        state.conversations.value.sort((a, b) => b.updatedAt - a.updatedAt)
        state.persist()
      }
      abort.abort()
      if (identity === epoch) { busy.value = false; controller = null; stage.value = null; live.value = null }
    }
  }

  async function prepareReview(eventId: string) {
    if (!canOperate.value || !/^[1-9][0-9]{0,9}$/.test(eventId)) return false
    const identity = epoch
    const conversationId = state.currentId.value
    const abort = new AbortController()
    controller = abort
    preparing.value = true
    error.value = ''
    try {
      const result = await getTrafficReviewDraft(eventId, abort.signal)
      if (identity !== epoch || state.currentId.value !== conversationId) return false
      state.createDraftConversation(`事件 #${eventId} 复核`)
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
    if (conversation && message && canSend.value) {
      if (conversation.serverOwned && !message.chatJob) message.clientRequestId = undefined
      await submit(conversation, message)
    }
  }

  return { ...state, live, reasoningMode, modeEnabled, initialize, sendMessage, retryMessage, busy, preparing, error, canSend, modelStatus, connected,
    prepareReview, uploadFiles, removeAttachment, mediaAccept, investigationsEnabled, canInvestigate,
    selectConversation, renameConversation, deleteConversation, loadMoreConversations, loadOlderMessages,
    hasMoreConversations, hasMoreMessages, loadingHistory, loadingList, hasLocalHistory, importing, importLocalHistory }
})
