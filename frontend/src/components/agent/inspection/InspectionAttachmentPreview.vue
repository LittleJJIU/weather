<script setup lang="ts">
import { ref, watch, onBeforeUnmount } from 'vue'
import { ElDialog, ElMessageBox } from 'element-plus'
import type { AgentMediaPreview } from '../../../types/agent'
import { useAuthStore } from '../../../store/auth'
import { getInspectionAttachment, previewInspectionAttachment, deleteInspectionAttachment,
  prepareInspectionAlarm, confirmInspectionAlarm, inspectionErrorMessage } from '../../../api/agent/inspection'

const props = defineProps<{ selection: AgentMediaPreview | null }>()
const emit = defineEmits<{ (event: 'close'): void; (event: 'changed'): void; (event: 'deleted', id: string): void; (event: 'attach', id: string): void }>()
const auth = useAuthStore()
const url = ref(''), text = ref(''), failure = ref(''), loading = ref(false), saving = ref(false)
let controller: AbortController | null = null, revision = 0
// Keep the same save key after unknown network outcomes: never auto-reissue Java writes.
const saveKeys = new Map<string, string>()
function clear() {
  revision++; controller?.abort(); controller = null
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = ''; text.value = ''; failure.value = ''; loading.value = false
}
watch(() => props.selection, async selection => {
  clear(); if (!selection) return
  const version = revision, session = auth.sessionKey
  controller = new AbortController(); loading.value = true
  try {
    if (selection.attachment.kind === 'text') {
      const data = await previewInspectionAttachment(selection.attachment.id, controller.signal)
      if (version === revision && session === auth.sessionKey) text.value = data.chunks.map(item => item.text).join('\n\n') || '该文件没有可提取文本。'
    } else {
      const blob = await getInspectionAttachment(selection.attachment.id, controller.signal)
      if (version === revision && session === auth.sessionKey) url.value = URL.createObjectURL(blob)
    }
  } catch (cause) { if (version === revision) failure.value = inspectionErrorMessage(cause) }
  finally { if (version === revision) loading.value = false }
}, { immediate: true })
watch(() => auth.sessionKey, () => { clear(); saveKeys.clear(); emit('close') })
onBeforeUnmount(clear)
async function download() {
  const selection = props.selection, session = auth.sessionKey, current = revision
  if (!selection) return
  try {
    const blob = await getInspectionAttachment(selection.attachment.id)
    if (current !== revision || session !== auth.sessionKey) return
    if (url.value) URL.revokeObjectURL(url.value)
    url.value = URL.createObjectURL(blob)
    const link = document.createElement('a'); link.href = url.value; link.download = selection.attachment.name; link.click()
  } catch (cause) { if (current === revision) failure.value = inspectionErrorMessage(cause) }
}
async function remove() {
  const selection = props.selection
  if (!selection) return
  try {
    await ElMessageBox.confirm('删除文件内容？历史关联记录仍会保留，删除后不能再分析。', '删除附件', { type: 'warning' })
    await deleteInspectionAttachment(selection.attachment.id)
    emit('deleted', selection.attachment.id); emit('changed'); emit('close')
  } catch (cause: any) { if (cause !== 'cancel' && cause !== 'close') failure.value = inspectionErrorMessage(cause) }
}
async function saveAlarm() {
  const resultId = props.selection?.attachment.metadata?.resultId
  if (typeof resultId !== 'string' || saving.value) return
  const session = auth.sessionKey
  saving.value = true
  try {
    const key = saveKeys.get(resultId) || crypto.randomUUID(); saveKeys.set(resultId, key)
    const prepared = await prepareInspectionAlarm(resultId, key)
    if (session !== auth.sessionKey) return
    if (prepared.status === 'completed') { text.value = '此结果已保存为告警。'; return }
    await ElMessageBox.confirm('确认将该真实分割结果写入告警库？无裂缝不会创建告警。结果未知时请人工核对，不要重新提交。', '确认保存告警', { type: 'warning' })
    if (session !== auth.sessionKey || !prepared.confirmationToken) return
    const confirmedKey = prepared.clientRequestId || key; saveKeys.set(resultId, confirmedKey)
    await confirmInspectionAlarm(resultId, confirmedKey, prepared.confirmationToken)
    if (session === auth.sessionKey) text.value = '已保存告警。'
  } catch (cause: any) { if (session === auth.sessionKey && cause !== 'cancel' && cause !== 'close') failure.value = inspectionErrorMessage(cause) }
  finally { saving.value = false }
}
</script>

<template>
  <ElDialog :model-value="!!selection" :title="selection?.attachment.name || '巡检附件'" width="min(900px, 94vw)"
    append-to-body destroy-on-close @close="emit('close')">
    <p v-if="loading">正在读取受权限保护的附件…</p>
    <p v-else-if="failure" role="alert">{{ failure }}</p>
    <template v-else>
      <img v-if="url && selection?.attachment.kind === 'image'" :src="url" alt="巡检图片或真实分割结果" />
      <video v-else-if="url && selection?.attachment.kind === 'video'" :src="url" controls preload="metadata"></video>
      <pre v-if="text">{{ text }}</pre>
      <p v-if="selection?.attachment.kind === 'video'">视频已安全存储，聊天暂不执行视频推理；可继续使用原巡检页面的视频分析流程。</p>
      <a v-if="url" :href="url" :download="selection?.attachment.name">下载附件</a>
      <button v-else type="button" @click="download">下载原文件</button>
    </template>
    <button v-if="selection?.attachment.metadata?.resultId" type="button" :disabled="saving || loading" @click="saveAlarm">确认保存为告警</button>
    <button v-if="selection && !selection.attachment.metadata?.derived" type="button" :disabled="saving || loading"
      @click="emit('attach', selection.attachment.id); emit('close')">用于下一条消息</button>
    <button type="button" :disabled="saving || loading" @click="remove">删除附件内容</button>
  </ElDialog>
</template>

<style scoped>
img, video { display: block; width: 100%; max-height: 65vh; object-fit: contain; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 60vh; overflow: auto; }
button, a { margin: 8px; }
</style>
