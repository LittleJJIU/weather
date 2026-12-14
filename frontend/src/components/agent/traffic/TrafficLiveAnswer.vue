<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ steps: string[]; text: string }>()
const labels: Record<string, string> = {
  preparing: '读取问题', retrieving: '检索历史', planning: '分析问题', answer: '整理结果', deep: '深度分析', memory: '核对任务',
  reviewing: '事件复核', queued: '排队', observing: '观察录像', summarizing: '汇总证据', validating: '校验引用',
  get_traffic_events: '查询事件', list_traffic_devices: '匹配设备', get_traffic_summary: '统计采样',
  get_traffic_situation: '分析拥堵', diagnose_traffic_pipeline: '诊断链路', list_traffic_simulations: '查询生成场景',
  show_traffic_page: '核对页面入口', list_traffic_reconstructions: '查询告警重建记录',
}
const progress = computed(() => {
  const result: string[] = []
  for (const step of props.steps) {
    const name = labels[step]
    if (name && result.at(-1) !== name) result.push(name)
  }
  if (props.text) result.push('生成回答')
  return result.slice(-5)
})
</script>

<template>
  <section class="live-turn" aria-label="Traffic 正在处理">
    <ol role="status" aria-live="polite">
      <li v-for="(name, i) in progress" :key="i">{{ name }}</li>
    </ol>
    <p v-if="text">{{ text }}</p>
  </section>
</template>

<style scoped>
.live-turn { color: var(--meta-text-main); margin: 0 0 1rem 2.5rem; max-width: 90%; }
ol { display: flex; flex-wrap: wrap; gap: .5rem; margin: 0; padding: 0; list-style: none; font-size: 13px; }
li { display: flex; align-items: center; opacity: .75; }
li + li::before { content: '›'; margin-right: .5rem; }
li:last-child { opacity: 1; font-weight: 600; }
li:last-child::after, p::after { content: ''; width: 6px; height: 6px; margin-left: 6px; display: inline-block;
  background: #59c7ff; border-radius: 50%; }
p { line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; margin: .6rem 0; }
</style>
