import { computed, ref, watch } from 'vue'
import { useAuthStore } from '../auth'
import { getUserInfo } from '../../api/auth'
import type { AgentChatTransport, AgentConversation, AgentMessage, AgentModelStatus, WorkspaceType } from '../../types/agent'

const VERSION = 1
const NEW_DRAFT = 'new'
const makeId = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`
const isRecord = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const isTime = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 8.64e15
const isId = (value: unknown): value is string => typeof value === 'string' && value.length > 0 && value !== NEW_DRAFT

// Strict, whitelisted storage hydration. A future server repository can replace
// read/persist without changing either workspace or shared chat components.
function readConversation(value: unknown, workspace: WorkspaceType): AgentConversation {
  if (!isRecord(value) || !isId(value.id) || value.workspace !== workspace ||
      typeof value.title !== 'string' || !value.title.trim() || !Array.isArray(value.messages) ||
      !isTime(value.createdAt) || !isTime(value.updatedAt)) throw new Error('Invalid conversation')
  const messageIds = new Set<string>()
  const messages: AgentMessage[] = value.messages.map((item: unknown) => {
    if (!isRecord(item) || !isId(item.id) || messageIds.has(item.id) ||
        typeof item.role !== 'string' || !['user', 'assistant', 'system'].includes(item.role) ||
        typeof item.content !== 'string' || !isTime(item.createdAt) ||
        (item.type !== undefined && (typeof item.type !== 'string' || !['text', 'image', 'tool-result'].includes(item.type))) ||
        (item.status !== undefined && (typeof item.status !== 'string' || !['local', 'pending', 'completed', 'error'].includes(item.status)))) {
      throw new Error('Invalid message')
    }
    messageIds.add(item.id)
    return {
      id: item.id, role: item.role as AgentMessage['role'], content: item.content,
      createdAt: item.createdAt, type: item.type as AgentMessage['type'],
      // A browser reload cannot resume an in-flight model request.
      status: item.status === 'pending' ? 'error' : item.status as AgentMessage['status'],
      clientRequestId: typeof item.clientRequestId === 'string' ? item.clientRequestId : undefined,
      error: item.status === 'pending' ? '上次请求未完成，可重试。' : typeof item.error === 'string' ? item.error.slice(0, 300) : undefined,
      warning: typeof item.warning === 'string' ? item.warning.slice(0, 300) : undefined,
    }
  })
  return {
    id: value.id, workspace, title: value.title.slice(0, 80), messages,
    createdAt: value.createdAt, updatedAt: value.updatedAt,
    backendConversationId: typeof value.backendConversationId === 'string' ? value.backendConversationId : undefined,
  }
}

export function createConversationState(workspace: WorkspaceType, transport?: {
  chat: AgentChatTransport
  errorMessage: (error: unknown) => string
}) {
  const auth = useAuthStore()
  const conversations = ref<AgentConversation[]>([])
  const currentId = ref<string | null>(null)
  const drafts = ref<Record<string, string>>(Object.create(null))
  const ready = ref(false)
  const storageNotice = ref('')
  const requestErrors = ref<Record<string, string>>(Object.create(null))
  const connectionStatus = ref<AgentModelStatus>(transport ? 'configured' : 'not-connected')
  const modelStatus = computed<AgentModelStatus>(() => conversations.value.some(conversation =>
    conversation.messages.some(message => message.status === 'pending')) ? 'pending' : connectionStatus.value)
  const verifiedToken = ref('')
  let storageKey: string | null = null
  let initializing: Promise<void> | null = null

  // Use the existing /auth/me identity, never a token-derived storage key or
  // shared anonymous bucket. If identity is unavailable, keep data in memory.
  const userId = computed(() => {
    if (!auth.token || verifiedToken.value !== auth.token) return null
    const id: unknown = auth.user?.id
    return (typeof id === 'number' && Number.isSafeInteger(id)) || (typeof id === 'string' && id.trim())
      ? String(id) : null
  })
  const currentConversation = computed(() => conversations.value.find(item => item.id === currentId.value) ?? null)
  const draftKey = () => currentId.value ?? NEW_DRAFT
  const draft = computed(() => drafts.value[draftKey()] ?? '')
  const pending = computed(() => currentConversation.value?.messages.some(item => item.status === 'pending') ?? false)
  const requestError = computed(() => currentId.value ? requestErrors.value[currentId.value] ?? '' : '')
  // Retry only the latest failed user message, never an earlier turn after new
  // messages have been sent. Reuse its message and request IDs without appending.
  const retryMessageId = computed(() => {
    const last = currentConversation.value?.messages.at(-1)
    return !pending.value && last?.role === 'user' && last.status === 'error' ? last.id : undefined
  })

  function reset() {
    conversations.value = []
    currentId.value = null
    drafts.value = Object.create(null)
    storageNotice.value = ''
    requestErrors.value = Object.create(null)
    connectionStatus.value = transport ? 'configured' : 'not-connected'
  }

  function loadIdentity() {
    reset()
    storageKey = userId.value ? `weather:agent:v${VERSION}:user:${encodeURIComponent(userId.value)}:${workspace}` : null
    if (!storageKey) return
    try {
      const raw = localStorage.getItem(storageKey)
      if (!raw) return
      const data: unknown = JSON.parse(raw)
      if (!isRecord(data) || data.version !== VERSION || !Array.isArray(data.conversations) || !isRecord(data.drafts)) {
        throw new Error('Invalid storage')
      }
      const restored = data.conversations.map(item => readConversation(item, workspace))
      if (transport) {
        for (const conversation of restored) {
          for (const message of conversation.messages) {
            if (message.status === 'pending') message.status = 'error'
          }
          if (conversation.messages.at(-1)?.status === 'error') {
            requestErrors.value[conversation.id] = '上次请求未完成，可重试最后一条消息。'
          }
        }
      }
      const ids = new Set(restored.map(item => item.id))
      if (ids.size !== restored.length) throw new Error('Duplicate conversation')
      const restoredDrafts: Record<string, string> = Object.create(null)
      for (const key of [NEW_DRAFT, ...ids]) {
        if (Object.hasOwn(data.drafts, key) && typeof data.drafts[key] === 'string') {
          Object.defineProperty(restoredDrafts, key, { value: data.drafts[key].slice(0, 20000), writable: true, enumerable: true, configurable: true })
        }
      }
      conversations.value = restored.sort((a, b) => b.updatedAt - a.updatedAt)
      currentId.value = typeof data.currentId === 'string' && ids.has(data.currentId) ? data.currentId : null
      drafts.value = restoredDrafts
    } catch {
      storageNotice.value = '本地记录无法读取，已切换到空白会话；可继续使用，后续保存将重建记录。'
    }
  }

  watch(() => auth.token, () => { verifiedToken.value = ''; ready.value = false }, { flush: 'sync' })
  watch([() => auth.token, userId], loadIdentity, { immediate: true, flush: 'sync' })

  async function initialize() {
    if (initializing) return initializing
    ready.value = false
    initializing = (async () => {
      const tokenAtStart = auth.token
      try {
        if (tokenAtStart) {
          const identity = await getUserInfo()
          if (auth.token === tokenAtStart) {
            auth.user = identity
            verifiedToken.value = tokenAtStart
          }
        }
      } catch {
        // The existing request interceptor still handles 401 as usual. Network
        // errors must not cause one user's records to enter another namespace.
      } finally {
        if (!storageKey) storageNotice.value = '无法确认登录用户，本次会话仅保留在内存中，刷新后丢失。'
        ready.value = true
      }
    })()
    try {
      await initializing
    } finally {
      initializing = null
    }
  }

  function persist() {
    if (!storageKey) return
    try {
      localStorage.setItem(storageKey, JSON.stringify({
        version: VERSION, conversations: conversations.value, currentId: currentId.value, drafts: drafts.value,
      }))
      storageNotice.value = ''
    } catch {
      storageNotice.value = '本地保存失败（存储空间不足或浏览器限制），当前内容仍在内存中，刷新后可能丢失。'
    }
  }

  function setDraft(value: string) {
    if (!ready.value) return
    drafts.value[draftKey()] = value.slice(0, 20000)
    persist()
  }
  function newConversation() {
    if (!ready.value) return
    currentId.value = null
    // Keep the unfinished new-conversation draft as well as all saved histories.
    persist()
  }
  function selectConversation(id: string) {
    if (!ready.value || !conversations.value.some(item => item.id === id)) return
    currentId.value = id
    persist()
  }
  function renameConversation(id: string, title: string) {
    const conversation = conversations.value.find(item => item.id === id)
    if (!ready.value || !conversation || !title.trim()) return
    conversation.title = title.trim().slice(0, 80)
    persist()
  }
  function deleteConversation(id: string) {
    if (!ready.value) return
    conversations.value = conversations.value.filter(item => item.id !== id)
    delete drafts.value[id]
    delete requestErrors.value[id]
    if (currentId.value === id) currentId.value = conversations.value[0]?.id ?? null
    persist()
  }
  function sendLocalMessage() {
    const content = draft.value.trim()
    if (!ready.value || !content) return
    const timestamp = Date.now()
    let conversation = currentConversation.value
    if (!conversation) {
      conversation = {
        id: makeId(), workspace, title: content.replace(/\s+/g, ' ').slice(0, 28),
        messages: [], createdAt: timestamp, updatedAt: timestamp,
      }
      conversations.value.unshift(conversation)
      delete drafts.value[NEW_DRAFT]
      currentId.value = conversation.id
      conversation = currentConversation.value!
    }
    const message: AgentMessage = {
      id: makeId(), role: 'user', type: 'text', content, createdAt: timestamp,
      status: 'local', clientRequestId: makeId(),
    }
    conversation.messages.push(message)
    conversation.updatedAt = timestamp
    conversations.value.sort((a, b) => b.updatedAt - a.updatedAt)
    delete drafts.value[conversation.id]
    persist()
    // Append locally first; each workspace's transport owns request completion.
    return { conversation, message: conversation.messages[conversation.messages.length - 1] }
  }

  async function dispatch(conversation: AgentConversation, message: AgentMessage) {
    if (!transport || conversation.messages.some(item => item.status === 'pending')) return
    const tokenAtStart = auth.token
    const userAtStart = userId.value
    // Match backend limits: newest 20 user/assistant messages, 4000 chars each,
    // 5000 total including this turn. Never send system/tool/error messages.
    let budget = 5000 - message.content.length
    const history: { role: 'user' | 'assistant'; content: string }[] = []
    const contextMessages: AgentMessage[] = []
    const previous = conversation.messages.slice(0, conversation.messages.indexOf(message))
    for (const item of previous.reverse()) {
      if ((item.role !== 'user' && item.role !== 'assistant') ||
          (item.type && item.type !== 'text') || item.status === 'error' || item.status === 'pending' || !item.content.trim()) continue
      if (history.length >= 20 || item.content.length > 4000 || item.content.length > budget) break
      history.unshift({ role: item.role, content: item.content })
      contextMessages.push(item)
      budget -= item.content.length
    }
    message.clientRequestId ??= makeId()
    message.status = 'pending'
    delete requestErrors.value[conversation.id]
    persist()
    // Deletion, logout or identity changes must discard late responses. A
    // selected conversation can change while its own request is in flight.
    const isCurrentOwner = () => auth.token === tokenAtStart && userId.value === userAtStart &&
      conversations.value.includes(conversation)
    try {
      const response = await transport.chat({
        workspace, message: message.content, history,
        conversationId: conversation.backendConversationId,
        clientRequestId: message.clientRequestId,
      })
      if (!isCurrentOwner()) return
      message.status = 'completed'
      // Older local-only messages are now actually sent as context. Update
      // their label only after a successful model response.
      for (const item of contextMessages) if (item.status === 'local') item.status = 'completed'
      conversation.backendConversationId = response.conversationId
      conversation.messages.push({
        id: makeId(), role: 'assistant', type: 'text', content: response.message,
        createdAt: Date.now(), status: 'completed', clientRequestId: message.clientRequestId,
      })
      connectionStatus.value = 'connected'
    } catch (error) {
      if (!isCurrentOwner()) return
      message.status = 'error'
      requestErrors.value[conversation.id] = transport.errorMessage(error)
      connectionStatus.value = 'error'
    } finally {
      if (isCurrentOwner()) {
        conversation.updatedAt = Date.now()
        conversations.value.sort((a, b) => b.updatedAt - a.updatedAt)
        persist()
      }
    }
  }

  async function sendMessage() {
    if (pending.value) return
    const sent = sendLocalMessage()
    if (sent) await dispatch(sent.conversation, sent.message)
  }

  async function retryMessage(id: string) {
    if (!ready.value || retryMessageId.value !== id || !currentConversation.value) return
    const conversation = currentConversation.value
    await dispatch(conversation, conversation.messages.at(-1)!)
  }

  return {
    conversations, currentId, currentConversation, draft, ready, storageNotice,
    initialize, setDraft, newConversation, selectConversation, renameConversation,
    deleteConversation, sendLocalMessage,
    sendMessage, retryMessage, pending, requestError, retryMessageId, modelStatus,
    persist, userId,
  }
}
