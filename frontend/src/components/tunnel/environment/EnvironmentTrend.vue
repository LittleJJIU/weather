<template>
  <div class="te-trend-mask" @click.self="$emit('close')" @keydown.esc="$emit('close')">
    <section ref="dialog" class="te-trend" role="dialog" aria-modal="true" :aria-label="`${sensor.name}历史趋势`" tabindex="-1">
      <header><div><h2>{{sensor.name}}</h2><span>{{sensor.unit}} · {{timeText(sensor.recorded_at)}}</span></div><button ref="closeButton" @click="$emit('close')" aria-label="关闭环境趋势">×</button></header>
      <div class="te-trend-controls"><button v-for="n in [1,6,24]" :key="n" :class="{active:hours===n}" @click="hours=n">最近 {{n}} 小时</button><button @click="load">刷新</button></div>
      <div v-if="error" class="te-message failed" role="alert">{{error}}</div>
      <div class="te-trend-stats"><span>下限 <b>{{numberText(sensor.lower_limit)}}</b></span><span>上限 <b>{{numberText(sensor.upper_limit)}}</b></span><span>原始采样 <b>{{history?.raw_count??0}}</b></span></div>
      <div ref="chartHost" class="te-chart" />
      <div v-if="loading" class="te-placeholder">正在读取趋势</div><div v-else-if="!history?.points.length&&!error" class="te-placeholder">该时段暂无读数</div>
      <div class="te-history-table"><table><thead><tr><th>时间</th><th>平均值</th><th>最小值</th><th>最大值</th><th>采样数</th></tr></thead><tbody><tr v-for="point in history?.points.slice(-30).reverse()" :key="point.time"><td>{{timeText(point.time)}}</td><td>{{numberText(point.value)}}</td><td>{{numberText(point.min)}}</td><td>{{numberText(point.max)}}</td><td>{{point.count}}</td></tr></tbody></table></div>
    </section>
  </div>
</template>
<script setup lang="ts">
import { nextTick,onBeforeUnmount,onMounted,ref,watch } from 'vue';
import { init } from 'echarts/core';
import { use } from 'echarts/core';
import { LineChart } from 'echarts/charts';
import { GridComponent,TooltipComponent,MarkLineComponent,DataZoomComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { getHistory } from './api';
import { trendOptions } from './trendChart';
import { errorText,numberText,timeText } from './types';
import type { History,Sensor } from './types';
use([LineChart,GridComponent,TooltipComponent,MarkLineComponent,DataZoomComponent,CanvasRenderer]);
const props=defineProps<{sensor:Sensor}>();defineEmits<{(e:'close'):void}>();
const hours=ref(1),history=ref<History>(),error=ref(''),loading=ref(false),chartHost=ref<HTMLElement>(),dialog=ref<HTMLElement>(),closeButton=ref<HTMLButtonElement>();
let chart:ReturnType<typeof init>|undefined,observer:ResizeObserver,controller:AbortController|undefined,revision=0;
const previousFocus=document.activeElement as HTMLElement|null;
async function load(){
  controller?.abort();controller=new AbortController();const current=++revision;loading.value=true;error.value='';history.value=undefined;
  try{const data=await getHistory(props.sensor.id,hours.value,controller.signal);if(current!==revision)return;history.value=data;await nextTick();draw()}
  catch(e){if(current===revision&&!controller?.signal.aborted){error.value=errorText(e);chart?.clear()}}
  finally{if(current===revision)loading.value=false}
}
function draw(){
  if(!history.value||!chartHost.value)return;if(!chart)chart=init(chartHost.value);
  chart.setOption(trendOptions(history.value),true)
}
function trap(event:KeyboardEvent){if(event.key!=='Tab'||!dialog.value)return;const focusable=Array.from(dialog.value.querySelectorAll<HTMLElement>('button,[tabindex="0"]'));const first=focusable[0],last=focusable.at(-1);if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus()}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus()}}
watch(hours,load);
onMounted(()=>{closeButton.value?.focus();dialog.value?.addEventListener('keydown',trap);observer=new ResizeObserver(()=>chart?.resize());if(chartHost.value)observer.observe(chartHost.value);void load()});
onBeforeUnmount(()=>{revision++;controller?.abort();observer?.disconnect();chart?.dispose();dialog.value?.removeEventListener('keydown',trap);previousFocus?.focus()});
</script>
