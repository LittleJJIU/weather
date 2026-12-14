import { computed, ref, watch } from 'vue'
import { useAuthStore } from '../auth'
import { getUserInfo } from '../../api/auth'
import { readTrafficSituations } from '../../types/trafficSituation'
import { readTrafficDiagnostics } from '../../types/trafficDiagnostic'
import type { AgentAttachment, AgentEvidence, AgentConversation, AgentMessage, WorkspaceType } from '../../types/agent'

const VERSION = 1
const NEW_DRAFT = 'new'
export const makeId = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`
const isRecord = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const isTime = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 8.64e15
const isId = (value: unknown): value is string => typeof value === 'string' && value.length > 0 && value !== NEW_DRAFT
const isRequestId = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(value)

interface PendingSubmission {
  conversationId: string
  title: string
  message: AgentMessage
}

function readAttachments(value: unknown): AgentAttachment[] {
  if (!Array.isArray(value)) return []
  return value.slice(0, 3).filter(item => isRecord(item) && typeof item.id === 'string' &&
    /^(?:[a-f0-9]{32}|event-[1-9][0-9]{0,9})$/.test(item.id) && typeof item.name === 'string' &&
    ['video', 'image', 'text'].includes(String(item.kind)) && ['upload', 'event'].includes(String(item.source)) &&
    typeof item.size === 'number' && Number.isFinite(item.size) && item.size >= 0).map(item => ({
      id: item.id, name: item.name.slice(0, 120), kind: item.kind, size: item.size, source: item.source,
      eventId: typeof item.eventId === 'number' ? item.eventId : undefined,
    }))
}

function readEvidence(value: unknown): AgentEvidence[] {
  if (!Array.isArray(value)) return []
  return value.slice(0, 3).flatMap(item => {
    const attachment = readAttachments([item])[0]
    if (!attachment) return []
    return [{ ...attachment, durationSeconds: typeof item.durationSeconds === 'number' && Number.isFinite(item.durationSeconds)
      ? item.durationSeconds : undefined, note: typeof item.note === 'string' ? item.note.slice(0, 500) : '',
      sampleStride: Number.isSafeInteger(item.sampleStride) ? item.sampleStride : undefined,
      ruleSource: ['event_snapshot', 'current_reference', 'unavailable'].includes(item.ruleSource) ? item.ruleSource : undefined,
      ruleSnapshotId: typeof item.ruleSnapshotId === 'string' && /^[a-f0-9]{64}$/.test(item.ruleSnapshotId) ? item.ruleSnapshotId : undefined,
      analyzedFrameCount: Number.isSafeInteger(item.analyzedFrameCount) ? item.analyzedFrameCount : undefined,
      windowStartSeconds: Number.isFinite(item.windowStartSeconds) ? item.windowStartSeconds : undefined,
      windowEndSeconds: Number.isFinite(item.windowEndSeconds) ? item.windowEndSeconds : undefined,
      frames: Array.isArray(item.frames) ? item.frames.slice(0, 600).filter((frame: any) =>
        Number.isSafeInteger(frame?.index) && frame.index > 0 && Number.isFinite(frame.timestampSeconds) && frame.timestampSeconds >= 0)
        .map((frame: any) => ({ index: frame.index, timestampSeconds: frame.timestampSeconds,
          sourceFrameIndex: Number.isSafeInteger(frame.sourceFrameIndex) ? frame.sourceFrameIndex : undefined })) : [],
    }]
  })
}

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
    const chatJob = workspace === 'traffic' && item.role === 'user' && item.chatJob === true &&
      typeof item.clientRequestId === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(item.clientRequestId)
    return {
      id: item.id, role: item.role as AgentMessage['role'], content: item.content,
      createdAt: item.createdAt, type: item.type as AgentMessage['type'],
      // Only a server-backed Traffic request can resume after reload.
      chatJob: chatJob || undefined,
      reasoningMode: item.reasoningMode === 'fast' || item.reasoningMode === 'deep' ? item.reasoningMode : undefined,
      status: item.status === 'pending' && !chatJob ? 'error' : item.status as AgentMessage['status'],
      clientRequestId: typeof item.clientRequestId === 'string' ? item.clientRequestId : undefined,
      investigationRunId: workspace === 'traffic' && typeof item.investigationRunId === 'string' &&
        /^[a-f0-9]{32}$/.test(item.investigationRunId) ? item.investigationRunId : undefined,
      citedFrames: workspace === 'traffic' && Array.isArray(item.citedFrames)
        ? item.citedFrames.slice(0, 32).filter(id => Number.isSafeInteger(id) && id > 0 && id <= 600) : undefined,
      situations: workspace === 'traffic' && item.role === 'assistant'
        ? readTrafficSituations(item.situations, item.situation) : undefined,
      pageLinks: workspace === 'traffic' && item.role === 'assistant' && Array.isArray(item.pageLinks)
        ? item.pageLinks.filter((label): label is string => typeof label === 'string').slice(0, 4) : undefined,
      trafficDiagnostics: workspace === 'traffic' && item.role === 'assistant'
        ? readTrafficDiagnostics(item.trafficDiagnostics) : undefined,
      error: item.status === 'pending' && !chatJob ? '上次请求未完成，可重试。'
        : typeof item.error === 'string' ? item.error.slice(0, 300) : undefined,
      warning: typeof item.warning === 'string' ? item.warning.slice(0, 300) : undefined,
      attachments: readAttachments(item.attachments), evidence: readEvidence(item.evidence),
    }
  })
  return {
    id: value.id, workspace, title: value.title.slice(0, 80), messages,
    createdAt: value.createdAt, updatedAt: value.updatedAt,
    backendConversationId: typeof value.backendConversationId === 'string' ? value.backendConversationId : undefined,
  }
}

export function createConversationState(workspace: WorkspaceType) {
  const auth = useAuthStore()
  const conversations = ref<AgentConversation[]>([])
  const currentId = ref<string | null>(null)
  const drafts = ref<Record<string, string>>(Object.create(null))
  const attachmentDrafts = ref<Record<string, AgentAttachment[]>>(Object.create(null))
  const ready = ref(false)
  const storageNotice = ref('')
  const serverMode = ref(false)
  const legacyConversations = ref<AgentConversation[]>([])
  const importedConversationIds = ref<string[]>([])
  const pendingSubmission = ref<PendingSubmission | null>(null)
  const savedSelection = ref<string | null>(null)
  const verifiedToken = ref('')
  let storageKey: string | null = null
  let initializing: Promise<void> | null = null

  // Use the existing /auth/me identity, never a token-derived storage key or
  // shared anonymous bucket. If identity is unavailable, keep data in memory.
  const userId = computed(() => {
    if (!auth.sessionKey || verifiedToken.value !== auth.sessionKey) return null
    const id: unknown = auth.user?.id
    return (typeof id === 'number' && Number.isSafeInteger(id)) || (typeof id === 'string' && id.trim())
      ? String(id) : null
  })
  const currentConversation = computed(() => conversations.value.find(item => item.id === currentId.value) ?? null)
  const draftKey = () => currentId.value ?? NEW_DRAFT
  const draft = computed(() => drafts.value[draftKey()] ?? '')
  const draftAttachments = computed(() => attachmentDrafts.value[draftKey()] ?? [])

  function reset() {
    conversations.value = []
    currentId.value = null
    drafts.value = Object.create(null)
    attachmentDrafts.value = Object.create(null)
    storageNotice.value = ''
    serverMode.value = false
    legacyConversations.value = []
    importedConversationIds.value = []
    pendingSubmission.value = null
    savedSelection.value = null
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
      const ids = new Set(restored.map(item => item.id))
      if (ids.size !== restored.length) throw new Error('Duplicate conversation')
      const restoredDrafts: Record<string, string> = Object.create(null)
      const cachedKeys = data.serverMode === true
        ? new Set([...Object.keys(data.drafts), ...Object.keys(isRecord(data.attachmentDrafts) ? data.attachmentDrafts : {})]
          .filter(key => /^[A-Za-z0-9_-]{1,80}$/.test(key))) : ids
      for (const key of [NEW_DRAFT, ...cachedKeys]) {
        if (Object.hasOwn(data.drafts, key) && typeof data.drafts[key] === 'string') {
          Object.defineProperty(restoredDrafts, key, { value: data.drafts[key].slice(0, 20000), writable: true, enumerable: true, configurable: true })
        }
      }
      conversations.value = restored.sort((a, b) => b.updatedAt - a.updatedAt)
      currentId.value = typeof data.currentId === 'string' && ids.has(data.currentId) ? data.currentId : null
      savedSelection.value = typeof data.currentId === 'string' && /^(?:local:)?[A-Za-z0-9_-]{1,80}$/.test(data.currentId)
        ? data.currentId : null
      if (Array.isArray(data.importedConversationIds)) {
        importedConversationIds.value = data.importedConversationIds.filter(id =>
          typeof id === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(id))
      }
      const pending = data.pendingSubmission
      if (data.serverMode === true && isRecord(pending) && isRequestId(pending.conversationId) &&
          typeof pending.title === 'string' && isRecord(pending.message)) {
        const message = pending.message
        if (isRequestId(message.id) && isRequestId(message.clientRequestId) && isTime(message.createdAt) &&
            typeof message.content === 'string' && message.content.length <= 4000 && message.content.trim()) {
          pendingSubmission.value = { conversationId: pending.conversationId, title: pending.title.slice(0, 80),
            message: { id: message.id, role: 'user', type: 'text', status: 'pending', chatJob: true,
              reasoningMode: message.reasoningMode === 'fast' || message.reasoningMode === 'deep' ? message.reasoningMode : undefined,
              clientRequestId: message.clientRequestId, createdAt: message.createdAt, content: message.content,
              attachments: readAttachments(message.attachments) } }
        }
      }
      drafts.value = restoredDrafts
      if (workspace === 'traffic' && isRecord(data.attachmentDrafts)) {
        for (const key of [NEW_DRAFT, ...cachedKeys]) {
          if (Object.hasOwn(data.attachmentDrafts, key)) attachmentDrafts.value[key] = readAttachments(data.attachmentDrafts[key])
        }
      }
    } catch {
      storageNotice.value = '本地记录无法读取，已切换到空白会话；可继续使用，后续保存将重建记录。'
    }
  }

  watch(() => auth.sessionKey, () => { verifiedToken.value = ''; ready.value = false }, { flush: 'sync' })
  watch([() => auth.sessionKey, userId], loadIdentity, { immediate: true, flush: 'sync' })

  async function initialize() {
    if (initializing) return initializing
    ready.value = false
    initializing = (async () => {
      const tokenAtStart = auth.sessionKey
      try {
        if (tokenAtStart) {
          const identity = await getUserInfo()
          if (auth.sessionKey === tokenAtStart) {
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
      const cached = serverMode.value
        ? [...legacyConversations.value, ...conversations.value.filter(item => !item.serverOwned && !item.localArchiveId).map(item => ({
          ...item, messages: [],
        }))]
        : conversations.value
      localStorage.setItem(storageKey, JSON.stringify({
        version: VERSION, conversations: cached, currentId: currentId.value, drafts: drafts.value,
        ...(serverMode.value ? { serverMode: true, importedConversationIds: importedConversationIds.value,
          pendingSubmission: pendingSubmission.value } : {}),
        ...(workspace === 'traffic' ? { attachmentDrafts: attachmentDrafts.value } : {}),
      }))
      storageNotice.value = ''
    } catch {
      storageNotice.value = '本地保存失败（存储空间不足或浏览器限制），当前内容仍在内存中，刷新后可能丢失。'
    }
  }

  function activateServerMode() {
    if (serverMode.value) return
    serverMode.value = true
    legacyConversations.value = conversations.value.filter(item => item.messages.length > 0)
    const archive = legacyConversations.value.map(item => ({
      ...item, id: `local:${item.id}`, localArchiveId: item.id, title: `${item.title}（本地）`,
    }))
    conversations.value = [...conversations.value.filter(item => item.messages.length === 0), ...archive]
    if (currentId.value && legacyConversations.value.some(item => item.id === currentId.value)) {
      currentId.value = `local:${currentId.value}`
    }
    if (!conversations.value.some(item => item.id === currentId.value)) currentId.value = null
  }

  function discardSentDraft(id: string, original: string) {
    if (drafts.value[id]?.trim() === original) delete drafts.value[id]
    persist()
  }

  function rememberSubmission(conversation: AgentConversation, message: AgentMessage) {
    pendingSubmission.value = {
      conversationId: conversation.id, title: conversation.title,
      message: { ...message },
    }
    persist()
  }

  function clearSubmission(requestId: string) {
    if (pendingSubmission.value?.message.clientRequestId === requestId) pendingSubmission.value = null
    persist()
  }

  function setDraft(value: string) {
    if (!ready.value) return
    drafts.value[draftKey()] = value.slice(0, 20000)
    persist()
  }
  function setAttachments(value: AgentAttachment[]) {
    if (!ready.value || workspace !== 'traffic') return
    attachmentDrafts.value[draftKey()] = readAttachments(value)
    persist()
  }
  function createDraftConversation(title: string) {
    if (!ready.value) return
    const now = Date.now()
    const conversation: AgentConversation = { id: makeId(), workspace, title: title.slice(0, 80),
      messages: [], createdAt: now, updatedAt: now }
    conversations.value.unshift(conversation)
    currentId.value = conversation.id
    persist()
    return conversation
  }
  function newConversation() {
    if (!ready.value) return
    currentId.value = null
    savedSelection.value = null
    // Keep the unfinished new-conversation draft as well as all saved histories.
    persist()
  }
  function selectConversation(id: string) {
    if (!ready.value || !conversations.value.some(item => item.id === id)) return
    currentId.value = id
    savedSelection.value = id
    persist()
  }
  function renameConversation(id: string, title: string) {
    const conversation = conversations.value.find(item => item.id === id)
    if (!ready.value || !conversation || !title.trim()) return
    const name = title.trim().slice(0, 80)
    const archived = legacyConversations.value.find(item => item.id === conversation.localArchiveId)
    if (archived) archived.title = name
    conversation.title = archived ? `${name}（本地）` : name
    persist()
  }
  function deleteConversation(id: string) {
    if (!ready.value) return
    const archivedId = conversations.value.find(item => item.id === id)?.localArchiveId
    if (archivedId) {
      legacyConversations.value = legacyConversations.value.filter(item => item.id !== archivedId)
      importedConversationIds.value = importedConversationIds.value.filter(item => item !== archivedId)
    }
    if (pendingSubmission.value?.conversationId === id) pendingSubmission.value = null
    conversations.value = conversations.value.filter(item => item.id !== id)
    delete drafts.value[id]
    delete attachmentDrafts.value[id]
    if (currentId.value === id) {
      currentId.value = conversations.value[0]?.id ?? null
      savedSelection.value = currentId.value
    }
    persist()
  }
  function sendLocalMessage() {
    const content = draft.value.trim()
    if (!ready.value || !content) return
    const timestamp = Date.now()
    const attachments = draftAttachments.value.map(item => ({ ...item }))
    let conversation = currentConversation.value
    if (!conversation) {
      conversation = {
        id: makeId(), workspace, title: content.replace(/\s+/g, ' ').slice(0, 28),
        messages: [], createdAt: timestamp, updatedAt: timestamp,
      }
      conversations.value.unshift(conversation)
      delete drafts.value[NEW_DRAFT]
      delete attachmentDrafts.value[NEW_DRAFT]
      currentId.value = conversation.id
      conversation = currentConversation.value!
    }
    const message: AgentMessage = {
      id: makeId(), role: 'user', type: 'text', content, createdAt: timestamp,
      status: 'local', clientRequestId: makeId(),
      ...(attachments.length ? { attachments } : {}),
    }
    conversation.messages.push(message)
    conversation.updatedAt = timestamp
    conversations.value.sort((a, b) => b.updatedAt - a.updatedAt)
    if (serverMode.value) drafts.value[conversation.id] = content
    else delete drafts.value[conversation.id]
    // Keep visible attachment chips for explicit follow-up questions; users can
    // remove them, and a new conversation has its own independent attachments.
    if (attachments.length) attachmentDrafts.value[conversation.id] = attachments
    persist()
    // Append locally first; each workspace's transport owns request completion.
    return { conversation, message: conversation.messages[conversation.messages.length - 1] }
  }

  return {
    conversations, currentId, currentConversation, draft, ready, storageNotice,
    initialize, setDraft, newConversation, selectConversation, renameConversation,
    deleteConversation, sendLocalMessage,
    persist, userId,
    serverMode, legacyConversations, importedConversationIds, savedSelection, activateServerMode, discardSentDraft,
    pendingSubmission, rememberSubmission, clearSubmission,
    draftAttachments, setAttachments, createDraftConversation,
  }
}
