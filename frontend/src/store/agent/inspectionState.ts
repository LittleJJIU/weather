import { computed, ref, watch, getCurrentScope, onScopeDispose } from 'vue'
import { useAuthStore } from '../auth'
import * as api from '../../api/agent/inspection'
import type { AgentConversation, AgentMessage, AgentAttachment } from '../../types/agent'

const makeId = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`
const LEGACY_NOTICE = '检测到旧版本地记录，原数据已保留，尚未迁移且未上传；此处仅展示服务器会话。'
type Outbox = { requestId: string; content: string; status: 'pending' | 'unknown' | 'failed'; error?: string;
  retryable?: boolean; attachmentIds?: string[]; attachments?: AgentAttachment[] }
type Page = { hasMore: boolean; before: number | null }
const summary = (item: api.InspectionConversation, messages: AgentMessage[] = []): AgentConversation => ({
  id: item.id, backendConversationId: item.id, workspace: 'inspection', title: item.title,
  createdAt: Date.parse(item.createdAt), updatedAt: Date.parse(item.updatedAt), messageCount: item.messageCount, messages,
})
const fromServer = (item: api.InspectionMessage): AgentMessage => ({
  id: 'sql-' + item.id, role: item.role, content: item.content, status: 'completed',
  createdAt: Date.parse(item.createdAt), clientRequestId: item.clientRequestId,
  metadata: { sequence: item.sequence, businessStatus: item.status || 'success',
    completionStatus: item.completion_status || ({ clarification: 'clarification', unsupported: 'unsupported', failed: 'unavailable' } as Record<string, string>)[item.status || ''] || 'completed',
    errorCode: item.error_code || '', retryable: item.retryable === true },
  sources: item.sources || [], attachments: item.attachments || [],
})

export function createInspectionServerState() {
  const auth = useAuthStore()
  const conversations = ref<AgentConversation[]>([]), currentId = ref<string | null>(null)
  const drafts = ref<Record<string, string>>({}), outbox = ref<Record<string, Outbox>>({})
  const pages = ref<Record<string, Page>>({}), ready = ref(false), loading = ref(false)
  const listing = ref(false), creating = ref(false), hasMoreConversations = ref(false)
  const storageNotice = ref(''), failure = ref(''), verifiedToken = ref(''), identity = ref<string | null>(null)
  const connected = ref(false)
  const attachmentDrafts = ref<Record<string, AgentAttachment[]>>({})
  const uploading = ref(false), failedUploads = ref<File[]>([])
  const attachmentFailure = ref('')
  const attachments = computed(() => attachmentDrafts.value[currentId.value || 'new'] || [])
  const legacyNoticeDismissed = ref(false)
  const storageNoticeDismissible = computed(() => storageNotice.value === LEGACY_NOTICE)
  let epoch = 0, offset = 0, key = '', initialized = ''
  let detailRevisions: Record<string, number> = {}
  let initialization: Promise<void> | null = null
  const controllers = new Set<AbortController>()
  let titleRefresh: { id: string; timer?: ReturnType<typeof setTimeout>; controller?: AbortController } | null = null
  function stopTitleRefresh(id?: string) {
    if (!titleRefresh || (id && titleRefresh.id !== id)) return
    if (titleRefresh.timer) clearTimeout(titleRefresh.timer)
    titleRefresh.controller?.abort()
    titleRefresh = null
  }
  watch(currentId, () => stopTitleRefresh(), { flush: 'sync' })
  if (getCurrentScope()) onScopeDispose(() => stopTitleRefresh())
  const userId = computed(() => verifiedToken.value === auth.sessionKey && auth.sessionKey ? identity.value : null)
  const historyConversations = computed(() => conversations.value.filter(item => (item.messageCount ?? 0) > 0))
  const currentConversation = computed(() => conversations.value.find(item => item.id === currentId.value) ?? null)
  const draft = computed(() => drafts.value[currentId.value ?? 'new'] ?? '')
  const blocksSend = (item?: Outbox) => !!item && (item.status !== 'failed' || item.retryable === true)
  const activeOutbox = computed(() => currentId.value ? outbox.value[currentId.value] : undefined)
  const pending = computed(() => creating.value || activeOutbox.value?.status === 'pending')
  // Request failures belong to the message. The page banner is reserved for
  // session loading, authentication and other global failures.
  const requestError = computed(() => failure.value)
  const retryMessageId = computed(() => activeOutbox.value && activeOutbox.value.status !== 'pending' &&
    (activeOutbox.value.status === 'unknown' || activeOutbox.value.retryable === true)
    ? 'request-' + activeOutbox.value.requestId : undefined)
  const hasMoreMessages = computed(() => !!(currentId.value && pages.value[currentId.value]?.hasMore))
  const canSend = computed(() => ready.value && !!userId.value && !loading.value && !pending.value && !blocksSend(activeOutbox.value) && !uploading.value)
  const modelStatus = computed(() => pending.value ? 'pending' : requestError.value ? 'error' : connected.value ? 'connected' : 'configured')
  const valid = (version: number) => version === epoch && !!userId.value

  function clear() {
    stopTitleRefresh()
    epoch += 1; detailRevisions = {}
    controllers.forEach(controller => controller.abort()); controllers.clear()
    conversations.value = []; currentId.value = null; drafts.value = {}; outbox.value = {}; pages.value = {}
    verifiedToken.value = ''; identity.value = null; key = ''; initialized = ''; initialization = null
    ready.value = false; loading.value = false; listing.value = false; creating.value = false
    hasMoreConversations.value = false; storageNotice.value = ''; failure.value = ''; connected.value = false; offset = 0
    legacyNoticeDismissed.value = false
    attachmentDrafts.value = {}; uploading.value = false; failedUploads.value = []
    attachmentFailure.value = ''
  }
  watch(() => auth.sessionKey, clear, { flush: 'sync' })

  function persist() {
    if (!key || !userId.value) return
    const recovery: Record<string, { requestId: string; status: string; retryable?: boolean; attachmentIds?: string[] }> = {}, savedDrafts = { ...drafts.value }
    for (const [id, item] of Object.entries(outbox.value)) {
      recovery[id] = { requestId: item.requestId, status: item.status, retryable: item.retryable,
        ...(item.attachmentIds?.length ? { attachmentIds: item.attachmentIds } : {}) }
      savedDrafts['recovery:' + id] = item.content
    }
    // No message history: recovery text is an uncommitted draft, not SQL data.
    try { localStorage.setItem(key, JSON.stringify({ version: 2, currentId: currentId.value, drafts: savedDrafts,
      recovery, legacyNoticeDismissed: legacyNoticeDismissed.value })) }
    catch { storageNotice.value = '草稿保存失败；聊天历史仍由服务器保存。' }
  }
  function restoreUI() {
    try {
      const raw = JSON.parse(localStorage.getItem(key) || '{}')
      legacyNoticeDismissed.value = raw.version === 2 && raw.legacyNoticeDismissed === true
      if (raw.version === 2) {
        if (typeof raw.currentId === 'string') currentId.value = raw.currentId
        drafts.value = Object.fromEntries(Object.entries(raw.drafts || {})
          .filter(([id, value]) => typeof value === 'string' && id.length < 180)
          .map(([id, value]) => [id, (value as string).slice(0, 20000)]))
        for (const [id, value] of Object.entries(raw.recovery || {})) {
          const item = value as { requestId?: string; status?: string; retryable?: boolean; attachmentIds?: string[] }, content = drafts.value['recovery:' + id]
          if (content && typeof item.requestId === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(item.requestId)) {
            outbox.value[id] = { content, requestId: item.requestId,
              attachmentIds: Array.isArray(item.attachmentIds) ? item.attachmentIds.filter(value => /^[a-f0-9]{32}$/.test(value)).slice(0, 3) : [],
              status: item.status === 'failed' ? 'failed' : 'unknown',
              retryable: item.status !== 'failed' || item.retryable === true,
              error: item.status === 'failed'
                ? (item.retryable === true ? '上次执行已失败，可重新执行。' : '上次执行已失败。')
                : '上次请求结果未知，请先恢复结果。' }
            if (!blocksSend(outbox.value[id])) drafts.value[id] ??= content
          }
        }
      }
      if (!legacyNoticeDismissed.value && localStorage.getItem(`weather:agent:v1:user:${encodeURIComponent(userId.value!)}:inspection`))
        storageNotice.value = LEGACY_NOTICE
    } catch { storageNotice.value = '无法读取本地界面偏好，正在加载服务器历史。' }
  }
  function dismissStorageNotice() {
    if (!userId.value || !storageNoticeDismissible.value) return
    legacyNoticeDismissed.value = true
    storageNotice.value = ''
    persist()
  }
  async function operation<T>(run: (signal: AbortSignal) => Promise<T>): Promise<T> {
    const controller = new AbortController(); controllers.add(controller)
    try { return await run(controller.signal) } finally { controllers.delete(controller) }
  }
  function mergeSummary(item: api.InspectionConversation) {
    const existing = conversations.value.find(value => value.id === item.id)
    if (existing) Object.assign(existing, summary(item, existing.messages))
    else conversations.value.push(summary(item))
    conversations.value.sort((a, b) => b.updatedAt - a.updatedAt || b.id.localeCompare(a.id))
  }
  function refreshFirstTitle(id: string) {
    const target = conversations.value.find(item => item.id === id)
    if (currentId.value !== id || target?.title !== '新会话' || target.messageCount !== 2) return
    stopTitleRefresh()
    const task = { id } as NonNullable<typeof titleRefresh>, version = epoch
    titleRefresh = task
    const delays = [1000, 2000, 3000, 5000, 8000, 12000]
    const active = () => titleRefresh === task && valid(version) && currentId.value === id
    function schedule(attempt: number) {
      if (!active() || attempt >= delays.length) { if (titleRefresh === task) stopTitleRefresh(); return }
      task.timer = setTimeout(async () => {
        task.controller = new AbortController()
        try {
          const data = await api.getInspectionConversation(id, undefined, task.controller.signal)
          if (!active()) return
          const row = conversations.value.find(item => item.id === id)
          // Only the title changes; a late poll must not replace messages or recency.
          if (!row) { stopTitleRefresh(id); return }
          row.title = data.title
          if (data.title !== '新会话' || data.messageCount !== 2) { stopTitleRefresh(id); return }
        } catch (cause: any) {
          if (!active()) return
          if ([401, 404].includes(cause.response?.status)) { stopTitleRefresh(id); return }
        }
        schedule(attempt + 1)
      }, delays[attempt])
    }
    schedule(0)
  }
  function decorate(id: string, messages: AgentMessage[]) {
    const item = outbox.value[id]
    if (!item) return messages
    if (messages.some(message => message.role === 'assistant' && message.clientRequestId === item.requestId)) {
      delete outbox.value[id]; delete drafts.value['recovery:' + id]; return messages
    }
    return [...messages, { id: 'request-' + item.requestId, role: 'user', content: item.content,
      createdAt: Date.now(), status: item.status, clientRequestId: item.requestId, error: item.error,
      metadata: { retryable: item.status === 'unknown' || item.retryable === true },
      attachments: item.attachments || [] } as AgentMessage]
  }
  async function loadMessages(id: string, older = false) {
    const version = epoch, revision = (detailRevisions[id] || 0) + 1, page = pages.value[id]
    detailRevisions[id] = revision
    if (older && (!page?.hasMore || !page.before)) return
    if (currentId.value === id) loading.value = true
    try {
      const data = await operation(signal => api.getInspectionConversation(id, older ? page.before! : undefined, signal))
      if (!valid(version) || revision !== detailRevisions[id]) return
      mergeSummary(data)
      const conversation = conversations.value.find(item => item.id === id)!
      const records = older ? [...data.messages.map(fromServer), ...conversation.messages.filter(item => item.status === 'completed')]
        : data.messages.map(fromServer)
      const unique = [...new Map(records.map(item => [item.id, item])).values()]
        .sort((a, b) => Number(a.metadata?.sequence) - Number(b.metadata?.sequence))
      conversation.messages = decorate(id, unique)
      pages.value[id] = { hasMore: data.hasMore, before: data.nextBeforeSequence }; persist()
    } catch (cause: any) {
      if (!valid(version) || revision !== detailRevisions[id]) return
      failure.value = api.inspectionErrorMessage(cause)
      if (cause.response?.status === 404) {
        conversations.value = conversations.value.filter(item => item.id !== id)
        delete outbox.value[id]; delete pages.value[id]
        if (currentId.value === id) currentId.value = null
        persist()
      }
    } finally { if (valid(version) && revision === detailRevisions[id] && currentId.value === id) loading.value = false }
  }
  async function loadMoreConversations(reset = false) {
    if (!userId.value || listing.value) return
    const version = epoch; listing.value = true
    try {
      const data = await operation(signal => api.listInspectionConversations(reset ? 0 : offset, signal))
      if (!valid(version)) return
      if (reset) conversations.value = []
      data.items.forEach(mergeSummary); offset = data.offset + data.items.length; hasMoreConversations.value = data.hasMore
    } catch (cause) { if (valid(version)) failure.value = api.inspectionErrorMessage(cause) }
    finally { if (valid(version)) listing.value = false }
  }
  async function initialize() {
    if (initialization) return initialization
    if (initialized === auth.sessionKey && ready.value) return
    const version = epoch, token = auth.sessionKey
    initialization = (async () => {
      if (!token) return
      try {
        if (!await auth.ensureSession()) throw new Error('Unverified login')
        const owner = auth.user
        if (version !== epoch || token !== auth.sessionKey) return
        auth.user = owner; identity.value = String(owner.id); verifiedToken.value = token
        key = `weather:inspection:ui:v2:user:${encodeURIComponent(identity.value)}`; restoreUI()
        const selection = currentId.value
        await loadMoreConversations(true)
        if (!valid(version)) return
        currentId.value = selection || conversations.value[0]?.id || null
        if (currentId.value) { await loadMessages(currentId.value); await loadAttachmentDrafts(currentId.value) }
        if (valid(version)) {
          ready.value = true; initialized = token
          if (currentId.value) refreshFirstTitle(currentId.value)
        }
      } catch { if (version === epoch) failure.value = '无法验证登录身份，请重新登录或稍后重试。' }
    })()
    try { await initialization } finally { if (version === epoch) initialization = null }
  }
  function setDraft(value: string) {
    if (!ready.value || !userId.value) return
    drafts.value[currentId.value ?? 'new'] = value.slice(0, 20000); persist()
  }
  async function newConversation(title = '新会话') {
    if (!ready.value || !userId.value || creating.value) return
    const version = epoch; creating.value = true; failure.value = ''
    try {
      const data = await operation(signal => api.createInspectionConversation(title, signal))
      if (!valid(version)) return
      mergeSummary(data); currentId.value = data.id
      drafts.value[data.id] = drafts.value.new || ''; delete drafts.value.new
      pages.value[data.id] = { hasMore: false, before: null }; persist(); return data.id
    } catch (cause) { if (valid(version)) failure.value = api.inspectionErrorMessage(cause) }
    finally { if (valid(version)) creating.value = false }
  }
  async function selectConversation(id: string) {
    if (!ready.value) return
    currentId.value = id; failure.value = ''; persist(); await loadMessages(id)
    await loadAttachmentDrafts(id)
    refreshFirstTitle(id)
  }
  async function renameConversation(id: string, title: string) {
    if (!ready.value || !title.trim()) return
    stopTitleRefresh(id)
    const version = epoch
    try {
      const data = await operation(signal => api.renameInspectionConversation(id, title.trim(), signal))
      if (valid(version)) { mergeSummary(data); failure.value = '' }
    } catch (cause) { if (valid(version)) failure.value = api.inspectionErrorMessage(cause) }
  }
  async function deleteConversation(id: string) {
    if (!ready.value || (outbox.value[id] && outbox.value[id].status !== 'failed')) {
      failure.value = '请先恢复或确认该会话的请求结果。'; return
    }
    const version = epoch
    try {
      stopTitleRefresh(id)
      await operation(signal => api.deleteInspectionConversation(id, signal))
      if (!valid(version)) return
      conversations.value = conversations.value.filter(item => item.id !== id)
      delete drafts.value[id]; delete pages.value[id]; delete outbox.value[id]; delete drafts.value['recovery:' + id]
      if (currentId.value === id) {
        currentId.value = conversations.value[0]?.id || null
        if (currentId.value) await loadMessages(currentId.value)
      }
      persist()
    } catch (cause) { if (valid(version)) failure.value = api.inspectionErrorMessage(cause) }
  }
  async function dispatch(id: string, item: Outbox, attempt = 0) {
    stopTitleRefresh(id)
    const version = epoch
    item.status = 'pending'; item.error = undefined; failure.value = ''
    const conversation = conversations.value.find(value => value.id === id)
    if (conversation) conversation.messages = decorate(id, conversation.messages.filter(value => value.status === 'completed'))
    persist()
    try {
      await operation(signal => api.chatInspection({ workspace: 'inspection', message: item.content,
        conversationId: id, clientRequestId: item.requestId, attachmentIds: item.attachmentIds }, signal))
      if (!valid(version) || outbox.value[id]?.requestId !== item.requestId) return
      delete outbox.value[id]; delete drafts.value['recovery:' + id]; connected.value = true
      await loadMessages(id) // SQL IDs, order and timestamps replace optimistic UI.
      if (valid(version)) refreshFirstTitle(id)
    } catch (cause: any) {
      if (!valid(version) || outbox.value[id]?.requestId !== item.requestId) return
      const status = cause.response?.status, detail = cause.response?.data?.detail
      if (status === 404) { delete outbox.value[id]; await loadMessages(id); return }
      const unknown = !status || status === 408 || status === 429 ||
        ['request_processing', 'conversation_busy', 'inspection_database_unavailable'].includes(detail?.code) ||
        (status >= 500 && detail?.requestId !== item.requestId)
      item.status = unknown ? 'unknown' : 'failed'
      // A rejected prompt needs editing even if the server suggests retrying.
      const needsEdit = status === 422 && detail?.code === 'model_request_rejected'
      item.retryable = unknown || (!needsEdit && detail?.retryable === true)
      item.error = api.inspectionErrorMessage(cause)
      await loadMessages(id)
      if (!valid(version)) return
      if (!outbox.value[id]) { refreshFirstTitle(id); return }
      if (!blocksSend(item) && outbox.value[id] === item) {
        drafts.value[id] ??= item.content
        attachmentDrafts.value[id] = item.attachments || []
      }
      if (unknown && !status && attempt === 0) { await dispatch(id, item, 1); return }
    } finally {
      if (valid(version)) {
        const target = conversations.value.find(value => value.id === id)
        if (target) target.messages = decorate(id, target.messages.filter(value => value.status === 'completed'))
        persist()
      }
    }
  }
  async function sendMessage() {
    if (!canSend.value || !draft.value.trim()) return
    if (draft.value.trim().length > 4000) { failure.value = '单条问题最多 4000 字。'; return }
    const content = draft.value.trim(), version = epoch
    const id = currentId.value || await newConversation()
    if (!id || !valid(version) || blocksSend(outbox.value[id])) return
    const files = [...(attachmentDrafts.value[id] || [])]
    outbox.value[id] = { requestId: makeId(), content, status: 'pending',
      attachmentIds: files.map(item => item.id).sort(), attachments: files }
    attachmentDrafts.value[id] = []; delete drafts.value[id]; persist()
    await dispatch(id, outbox.value[id])
  }
  async function retryMessage(messageId: string) {
    const id = currentId.value, item = id ? outbox.value[id] : undefined
    if (!ready.value || !id || !item || item.status === 'pending' ||
        !blocksSend(item) || messageId !== 'request-' + item.requestId) return
    // Unknown requests must keep the original ID. A confirmed retryable failure starts a new request.
    if (item.status === 'failed') item.requestId = makeId()
    await dispatch(id, item)
  }
  async function refresh() {
    if (!userId.value) { await initialize(); return }
    failure.value = ''
    const id = currentId.value
    await loadMoreConversations(true)
    if (id) { await loadMessages(id); await loadAttachmentDrafts(id) }
  }
  async function loadAttachmentDrafts(id: string) {
    const version = epoch
    try {
      const data = await operation(signal => api.listInspectionAttachments(id, signal))
      if (!valid(version)) return
      attachmentDrafts.value[id] = data.items; attachmentFailure.value = ''
      const item = outbox.value[id]
      if (item?.attachmentIds?.length) {
        const files = await Promise.all(item.attachmentIds.map(ident => operation(signal => api.previewInspectionAttachment(ident, signal))))
        if (valid(version) && outbox.value[id] === item) {
          item.attachments = files.map(value => value.attachment)
          const conversation = conversations.value.find(value => value.id === id)
          if (conversation) conversation.messages = decorate(id, conversation.messages.filter(value => value.status === 'completed'))
        }
      }
    } catch (cause) { if (valid(version)) attachmentFailure.value = '附件列表恢复失败，可刷新重试。' }
  }
  async function uploadAttachments(files: File[]) {
    if (!ready.value || !userId.value || uploading.value || blocksSend(activeOutbox.value)) return
    const version = epoch, id = currentId.value || await newConversation()
    if (!id || !valid(version)) return
    if ((attachmentDrafts.value[id]?.length || 0) + files.length > 3) {
      attachmentFailure.value = '每条消息最多3个附件。'; return
    }
    uploading.value = true; attachmentFailure.value = ''; failedUploads.value = []
    try {
      for (const file of files) {
        if (!valid(version)) break
        try {
          const attachment = await operation(signal => api.uploadInspectionAttachment(file, id, signal))
          if (valid(version)) attachmentDrafts.value[id] = [...(attachmentDrafts.value[id] || []), attachment]
        } catch (cause) {
          if (valid(version)) { failedUploads.value.push(file); attachmentFailure.value = api.inspectionErrorMessage(cause) }
        }
      }
    } finally { if (valid(version)) uploading.value = false }
  }
  async function removeAttachment(ident: string) {
    const version = epoch, id = currentId.value
    if (!id || !ready.value || uploading.value || pending.value) return
    try {
      await operation(signal => api.deleteInspectionAttachment(ident, signal))
      if (!valid(version)) return
      forgetAttachment(ident)
    } catch (cause) { if (valid(version)) attachmentFailure.value = api.inspectionErrorMessage(cause) }
  }
  function forgetAttachment(ident: string) {
      const id = currentId.value
      if (!id || !userId.value) return
      attachmentDrafts.value[id] = (attachmentDrafts.value[id] || []).filter(item => item.id !== ident)
      const item = outbox.value[id]
      if (item?.status === 'failed') {
        item.attachmentIds = item.attachmentIds?.filter(value => value !== ident)
        item.attachments = item.attachments?.filter(value => value.id !== ident)
      }
      persist()
  }
  async function retryUploads() { const files = [...failedUploads.value]; await uploadAttachments(files) }
  async function attachExisting(ident: string) {
    const version = epoch, id = currentId.value
    if (!id || !canSend.value || attachments.value.length >= 3) return
    try {
      const data = await operation(signal => api.previewInspectionAttachment(ident, signal))
      if (valid(version) && currentId.value === id && !(attachmentDrafts.value[id] || []).some(item => item.id === ident))
        attachmentDrafts.value[id] = [...(attachmentDrafts.value[id] || []), data.attachment]
    } catch (cause) { if (valid(version)) attachmentFailure.value = api.inspectionErrorMessage(cause) }
  }
  watch(() => auth.isAuthenticated, authenticated => {
    if (authenticated && !ready.value) void initialize()
  })
  return { conversations, historyConversations, currentId, currentConversation, draft, ready, storageNotice, storageNoticeDismissible,
    attachments, uploading, failedUploads, attachmentFailure, uploadAttachments, removeAttachment, forgetAttachment, retryUploads, attachExisting,
    dismissStorageNotice, userId,
    pending, requestError, retryMessageId, modelStatus, canSend, loading, listing, hasMoreMessages,
    hasMoreConversations, initialize, setDraft, newConversation, selectConversation, renameConversation,
    deleteConversation, sendMessage, retryMessage, loadMoreConversations, refresh,
    loadOlderMessages: () => currentId.value ? loadMessages(currentId.value, true) : undefined, persist, clear }
}
