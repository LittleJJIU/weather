<script setup lang="ts">
import { User, ChatDotRound } from '@element-plus/icons-vue'
import { computed, ref } from 'vue'
import type { AgentAttachment, AgentMediaPreview, AgentMessage } from '../../../types/agent'
import AgentAttachmentList from './AgentAttachmentList.vue'
const props = defineProps<{ message: AgentMessage; label: string; retryEnabled?: boolean }>()
const emit = defineEmits<{ (event: 'retry', id: string): void; (event: 'preview', value: AgentMediaPreview): void }>()
const citedEvidence = computed(() => {
  const attachment = props.message.evidence?.[0]
  if (!attachment || !props.message.citedFrames?.length) return
  const frames = attachment.frames.filter(frame => props.message.citedFrames?.includes(frame.index))
  if (frames.length) return { attachment, frames }
})
function previewEvidence(attachment: AgentAttachment, timestamp?: number) {
  emit('preview', { attachment, timestamp, investigationRunId: props.message.investigationRunId })
}
const expanded = ref<Record<string, boolean>>({})
const time = (timestamp: number) => new Date(timestamp).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
type InlinePart = { text: string; strong: boolean }
type MarkdownBlock = { type: 'paragraph' | 'ordered' | 'reference'; items: InlinePart[][] }
const inlineMarkdown = (text: string): InlinePart[] => text.split(/(\*\*[^*\n]+\*\*)/g)
  .filter(Boolean).map(part => part.startsWith('**') && part.endsWith('**')
    ? { text: part.slice(2, -2), strong: true } : { text: part, strong: false })
const markdownBlocks = (text: string): MarkdownBlock[] => {
  const blocks: MarkdownBlock[] = []; let paragraph: string[] = []
  const flush = () => { if (paragraph.length) blocks.push({ type: 'paragraph', items: [inlineMarkdown(paragraph.join('\n'))] }); paragraph = [] }
  for (const line of text.split(/\r?\n/)) {
    if (/^\s*(?:\*\*)?参考\s*[:：]/.test(line)) {
      flush()
      blocks.push({ type: 'reference', items: [inlineMarkdown(line.trim())] })
      continue
    }
    const ordered = line.match(/^\s*\d+[.)、]\s+(.+)$/)
    if (ordered) {
      flush()
      const previous = blocks.at(-1)
      const item = inlineMarkdown(ordered[1])
      if (previous?.type === 'ordered') previous.items.push(item)
      else blocks.push({ type: 'ordered', items: [item] })
    } else if (!line.trim()) flush()
    else paragraph.push(line)
  }
  flush(); return blocks
}
</script>

<template>
  <article class="agent-message" :class="message.role">
    <div class="message-avatar"><User v-if="message.role === 'user'" /><ChatDotRound v-else /></div>
    <div class="message-body">
      <div class="message-heading"><span>{{ message.role === 'user' ? '你' : message.role === 'system' ? '系统' : `${label} Agent` }}</span><time :datetime="new Date(message.createdAt).toISOString()">{{ time(message.createdAt) }}</time></div>
      <div class="message-bubble">
        <template v-for="(block, blockIndex) in markdownBlocks(message.type && message.type !== 'text' ? '此消息类型待接入' : message.content)" :key="blockIndex">
          <ol v-if="block.type === 'ordered'" class="markdown-ordered">
            <li v-for="(item, itemIndex) in block.items" :key="itemIndex"><template v-for="(part, partIndex) in item" :key="partIndex"><strong v-if="part.strong">{{ part.text }}</strong><span v-else>{{ part.text }}</span></template></li>
          </ol>
          <p v-else class="markdown-paragraph" :class="{ 'detection-metrics': block.items[0]?.[0]?.text === '检测指标', 'reference-note': message.role === 'assistant' && block.type === 'reference' }"><template v-for="(part, partIndex) in block.items[0]" :key="partIndex"><strong v-if="part.strong">{{ part.text }}</strong><span v-else>{{ part.text }}</span></template></p>
        </template>
      </div>
      <slot name="result" />
      <AgentAttachmentList :attachments="message.attachments || []" :inline-derived="message.role === 'assistant'" @preview="$emit('preview', $event)" />
      <div v-if="citedEvidence" class="evidence-list" aria-label="结论引用的录像时间点">
        <strong>结论引用</strong>
        <div class="evidence-times cited-evidence-times">
          <button v-for="frame in citedEvidence.frames" :key="frame.index" type="button"
            @click="previewEvidence(citedEvidence.attachment, frame.timestampSeconds)">
            帧 {{ frame.index }} · {{ frame.timestampSeconds.toFixed(3) }}s
          </button>
        </div>
      </div>
      <div v-if="message.evidence?.length" class="evidence-list" aria-label="本次复核依据">
        <div v-for="(item, index) in message.evidence" :key="item.id" class="evidence-source">
          <button type="button" class="evidence-title" @click="previewEvidence(item)">附件{{ index + 1 }} · {{ item.name }} · 查看原件</button>
          <p>{{ item.note }}</p>
          <p v-if="item.frames.length && item.analyzedFrameCount !== undefined">已分析 {{ item.analyzedFrameCount }} / {{ item.frames.length }} 个采样点</p>
          <p v-if="item.ruleSource">规则来源：{{ { event_snapshot: '事发时快照', current_reference: '当前配置参考（非历史快照）', unavailable: '未关联规则' }[item.ruleSource] || item.ruleSource }}</p>
          <div class="evidence-times">
            <button v-for="frame in item.frames.slice(0, expanded[item.id] ? undefined : 12)" :key="frame.index" type="button"
              @click="previewEvidence(item, frame.timestampSeconds)">
              帧{{ String(frame.index).padStart(2, '0') }} · {{ frame.timestampSeconds.toFixed(3) }}s
            </button>
            <button v-if="item.frames.length > 12" type="button" @click="expanded[item.id] = !expanded[item.id]">
              {{ expanded[item.id] ? '收起采样点' : `展开全部 ${item.frames.length} 个采样点` }}
            </button>
          </div>
        </div>
      </div>
      <small v-if="message.status === 'local'" class="message-state">仅本地保存 · 未发送至模型</small>
      <small v-else-if="message.status === 'pending'" class="message-state">正在处理…</small>
      <small v-else-if="message.status === 'error'" class="message-state error">{{ message.error || '请求失败' }}
        <button v-if="retryEnabled && message.role === 'user'" class="retry-button" @click="$emit('retry', message.id)">重试</button>
      </small>
      <small v-else-if="message.status === 'unknown' || message.status === 'failed'" class="message-state error">
        {{ message.status === 'unknown' ? '暂未获取到回答' : (message.error || '本次请求未完成') }}
        <button v-if="retryEnabled && message.role === 'user' && message.metadata?.retryable !== false" class="retry-button" @click="$emit('retry', message.id)">
          {{ message.status === 'unknown' ? '恢复结果' : '重新执行' }}
        </button>
      </small>
      <small v-if="message.source === 'imported'" class="message-state">本地导入</small>
      <small v-if="message.warning" class="message-state error">{{ message.warning }}</small>
    </div>
  </article>
</template>

<style scoped>
.agent-message { display: flex; gap: 12px; margin: 0 auto 28px; max-width: 880px; }
.message-avatar { display: flex; align-items: center; justify-content: center; width: 32px; height: 32px; flex-shrink: 0; border-radius: 9px; background: var(--meta-primary-dim); color: var(--meta-primary); }
.message-body { min-width: 0; max-width: min(80%, 740px); }
.message-heading { display: flex; align-items: center; gap: 12px; font-size: 12px; margin: 2px 0 9px; color: var(--meta-text-sub); }
time { font-size: 11px; opacity: .75; }
.message-bubble { padding: 14px 18px; line-height: 1.85; font-size: 14px; white-space: pre-wrap; overflow-wrap: anywhere; background: rgba(5, 45, 98, .65); border: 1px solid rgba(130, 210, 255, .18); border-radius: 0 12px 12px 12px; }
.markdown-paragraph { margin: 0; }
.reference-note { color: #9ca3af; font-size: 12px; font-weight: 400; line-height: 1.65; }
.reference-note strong { color: inherit; font-weight: inherit; }
.detection-metrics { padding: 12px 16px; border: 1px solid var(--meta-primary-dim); border-radius: 8px; background: rgba(0, 15, 42, .4); font-variant-numeric: tabular-nums; }
.markdown-paragraph + .markdown-paragraph, .markdown-paragraph + .markdown-ordered, .markdown-ordered + .markdown-paragraph { margin-top: .7em; }
.markdown-ordered { margin: 0; padding-left: 1.6em; white-space: normal; }
.markdown-ordered li + li { margin-top: .25em; }
.user { flex-direction: row-reverse; }
.user .message-avatar { background: rgba(55, 160, 255, .35); color: var(--meta-text-main); }
.user .message-heading { justify-content: flex-end; }
.user .message-bubble { border-radius: 12px 0 12px 12px; background: rgba(25, 113, 199, .55); }
.message-state { display: block; color: var(--meta-text-sub); opacity: .8; font-size: 11px; margin-top: 8px; }
.user .message-state { text-align: right; }
.error { color: var(--meta-accent-warning); }
.retry-button { margin-left: 8px; padding: 3px 8px; color: inherit; background: transparent; border: 1px solid currentColor; border-radius: 4px; cursor: pointer; }
.evidence-list { margin-top: 10px; border: 1px solid var(--meta-border); border-radius: 8px; padding: 10px; font-size: 12px; }
.evidence-source + .evidence-source { margin-top: 12px; }
.evidence-title { border: 0; padding: 0; color: var(--meta-primary); background: transparent; text-align: left; overflow-wrap: anywhere; }
.evidence-source p { color: var(--meta-text-sub); line-height: 1.6; margin: 6px 0; }
.evidence-times { display: flex; flex-wrap: wrap; gap: 5px; }
.cited-evidence-times { margin-top: 6px; }
.evidence-times button { background: transparent; border: 1px solid var(--meta-border); border-radius: 4px; padding: 4px 6px; color: var(--meta-text-main); }
@media (max-width: 600px) { .message-body { max-width: calc(100% - 44px); } .message-bubble { padding: 12px; } }
</style>
