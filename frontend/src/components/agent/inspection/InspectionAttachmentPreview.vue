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
    await ElMessageBox.confirm('删除文件内容？历史关联记录仍会保留，删除后不能再分析。', '删除附件', { type: 'warning', customClass: 'agent-session-dialog', modalClass: 'agent-session-overlay' })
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
    await ElMessageBox.confirm('确认将该真实分割结果写入告警库？无裂缝不会创建告警。结果未知时请人工核对，不要重新提交。', '确认保存告警', { type: 'warning', customClass: 'agent-session-dialog', modalClass: 'agent-session-overlay' })
    if (session !== auth.sessionKey || !prepared.confirmationToken) return
    const confirmedKey = prepared.clientRequestId || key; saveKeys.set(resultId, confirmedKey)
    await confirmInspectionAlarm(resultId, confirmedKey, prepared.confirmationToken)
    if (session === auth.sessionKey) text.value = '已保存告警。'
  } catch (cause: any) { if (session === auth.sessionKey && cause !== 'cancel' && cause !== 'close') failure.value = inspectionErrorMessage(cause) }
  finally { saving.value = false }
}
</script>

<template>
  <ElDialog class="inspection-attachment-dialog" modal-class="agent-session-overlay" align-center :model-value="!!selection" :title="selection?.attachment.name || '巡检附件'" width="min(900px, 94vw)"
    append-to-body destroy-on-close @close="emit('close')">
    <div class="attachment-preview-body">
    <p v-if="loading" class="preview-status">正在读取受权限保护的附件…</p>
    <p v-else-if="failure" class="preview-error" role="alert">{{ failure }}</p>
    <template v-else>
      <img v-if="url && selection?.attachment.kind === 'image'" :src="url" alt="巡检图片或真实分割结果" />
      <video v-else-if="url && selection?.attachment.kind === 'video'" :src="url" controls preload="metadata"></video>
      <pre v-if="text">{{ text }}</pre>
      <p v-if="selection?.attachment.kind === 'video'">视频已安全存储，聊天暂不执行视频推理；可继续使用原巡检页面的视频分析流程。</p>
    </template>
    </div>
    <template #footer>
    <div class="attachment-preview-actions">
      <a v-if="url && !loading && !failure" class="preview-action" :href="url" :download="selection?.attachment.name">下载附件</a>
      <button v-else type="button" class="preview-action" :disabled="loading" @click="download">下载原文件</button>
    <button class="preview-action primary" v-if="selection?.attachment.metadata?.resultId" type="button" :disabled="saving || loading" @click="saveAlarm">保存告警</button>
    <button class="preview-action" v-if="selection && !selection.attachment.metadata?.derived" type="button" :disabled="saving || loading"
      @click="emit('attach', selection.attachment.id); emit('close')">用于下一条消息</button>
    <button class="preview-action danger" type="button" :disabled="saving || loading" @click="remove">删除附件内容</button>
    </div>
    </template>
  </ElDialog>
</template>

<style>
/* The dialog is teleported to body; keep its theme under a dedicated class. */
.el-dialog.inspection-attachment-dialog {
  --el-dialog-bg-color: #071428;
  --el-text-color-primary: var(--meta-text-main, #e6f4ff);
  --el-text-color-regular: var(--meta-text-sub, #a9c5df);
  --el-color-primary: var(--meta-primary, #00eaff);
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--meta-primary-dim, rgba(0, 234, 255, .25));
  border-radius: 12px;
  background: linear-gradient(160deg, #0d1f3c, #071428);
  color: var(--meta-text-main, #e6f4ff);
  font-family: var(--font-main), 'Microsoft YaHei', sans-serif;
  box-shadow: 0 0 60px rgba(0, 234, 255, .08), 0 24px 48px rgba(0, 0, 0, .6);
}
.inspection-attachment-dialog::before { content: ''; position: absolute; inset: 0 0 auto; height: 3px; background: linear-gradient(90deg, transparent, var(--meta-primary, #00eaff) 40%, #0080ff 70%, transparent); }
.inspection-attachment-dialog .el-dialog__header { margin: 0; padding: 22px 56px 18px 24px; border-bottom: 1px solid rgba(255, 255, 255, .08); }
.inspection-attachment-dialog .el-dialog__title { display: block; overflow-wrap: anywhere; font-size: 16px; font-weight: 600; line-height: 1.5; }
.inspection-attachment-dialog .el-dialog__headerbtn { top: 16px; right: 16px; width: 32px; height: 32px; border-radius: 6px; }
.inspection-attachment-dialog .el-dialog__headerbtn:hover { background: rgba(255, 255, 255, .08); }
.inspection-attachment-dialog .el-dialog__body { padding: 20px 24px; color: inherit; }
.inspection-attachment-dialog .el-dialog__footer { padding: 16px 24px 20px; border-top: 1px solid rgba(255, 255, 255, .08); }
.inspection-attachment-dialog .attachment-preview-body { max-height: 65vh; overflow: auto; }
.inspection-attachment-dialog img, .inspection-attachment-dialog video { display: block; width: 100%; max-height: 65vh; object-fit: contain; border-radius: 6px; background: rgba(0, 10, 28, .4); }
.inspection-attachment-dialog pre { margin: 0; padding: 16px; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.7; background: rgba(0, 10, 28, .4); border-radius: 6px; }
.inspection-attachment-dialog p { font-size: 13px; line-height: 1.7; color: var(--meta-text-sub, #a9c5df); }
.inspection-attachment-dialog .preview-error { color: #ff8e91; }
.inspection-attachment-dialog .attachment-preview-actions { display: flex; justify-content: flex-end; align-items: center; flex-wrap: wrap; gap: 10px; }
.inspection-attachment-dialog .preview-action { display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; min-height: 36px; margin: 0; padding: 8px 16px; border: 1px solid rgba(255, 255, 255, .16); border-radius: 6px; background: rgba(255, 255, 255, .06); color: var(--meta-text-main, #e6f4ff); font: inherit; font-size: 13px; text-decoration: none; cursor: pointer; }
.inspection-attachment-dialog .preview-action:hover { background: rgba(255, 255, 255, .1); border-color: var(--meta-primary, #00eaff); }
.inspection-attachment-dialog .preview-action.primary { color: #00182e; background: linear-gradient(135deg, var(--meta-primary, #00eaff), #0080ff); border-color: transparent; font-weight: 600; }
.inspection-attachment-dialog .preview-action.danger { color: #ff8e91; border-color: rgba(255, 142, 145, .3); }
.inspection-attachment-dialog .preview-action:disabled { opacity: .45; cursor: not-allowed; }
.inspection-attachment-dialog .preview-action:focus-visible { outline: 2px solid var(--meta-primary, #00eaff); outline-offset: 3px; }
@media (max-width: 600px) {
  .inspection-attachment-dialog .el-dialog__body { padding: 16px; }
  .inspection-attachment-dialog .el-dialog__footer { padding: 16px; }
  .inspection-attachment-dialog .attachment-preview-actions { justify-content: flex-start; }
}
</style>
