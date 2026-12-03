<template>
  <section class="tl-workspace">
    <div class="tl-toolbar">
      <div class="tl-title"><h2>{{mode==='monitor'?'监测画面':'视频源管理'}}</h2><span>{{runningCount}} 路运行 <i /> 共 {{sources.items.length}} 路</span></div>
      <div class="tl-resource" v-for="gpu in sources.runtime.resources?.gpus" :key="gpu.index"><i />显卡 {{gpu.index}}<b>{{Math.round(gpu.utilization_percent)}}%</b><span>可用 {{Math.round(gpu.free_mb)}} MB</span></div>
      <button :disabled="busy" @click="refresh"><Refresh />刷新</button>
      <button v-if="mode==='configure'&&sources.can_manage" :class="{active:showSchedule}" @click="showSchedule=!showSchedule"><Operation />调度设置</button>
      <button v-if="sources.can_manage" class="tn-primary" :disabled="sources.items.length>=9" @click="edit()"><Plus />接入视频源</button>
    </div>
    <div v-if="error" class="te-message failed" role="alert">{{error}}</div>
    <form v-if="mode==='configure'&&showSchedule" class="tn-panel tl-schedule" @submit.prevent="saveSchedule">
      <label><input v-model="policy.automatic" type="checkbox" />自动估计处理能力</label>
      <label>处理预算利用率<input v-model.number="policy.utilization" type="number" min="0.2" max="0.95" step="0.05" required /></label>
      <label v-if="!policy.automatic">总处理帧率<input v-model.number="policy.manual_fps" type="number" min="1" max="120" required /></label>
      <button class="tn-primary" :disabled="busy">保存调度</button>
    </form>
    <template v-if="mode==='monitor'">
      <div class="tl-layout">
        <div class="tl-grid-scroll" aria-label="监测画面列表" tabindex="0">
          <div class="tl-grid">
            <CameraTile v-for="camera in sources.items" :key="camera.id" :camera="camera" :runtime="sources.runtime.cameras[camera.id]" :can-manage="sources.can_manage" :busy="busy" :selected="selected===camera.id" @select="select" @configure="edit" @toggle="toggle" />
            <div v-for="slot in emptySlots" :key="`empty-${slot}`" class="tl-camera-placeholder">
              <div class="tl-placeholder-top"><span>监测通道 {{sources.items.length+slot}}</span><small>未接入</small></div>
              <div><VideoCamera /><button v-if="sources.can_manage" @click="edit()"><Plus />接入视频源</button></div>
            </div>
          </div>
        </div>
        <aside class="tl-sidebar">
          <EnvironmentPanel :sections="sections" :selected-section="selectedSection" :sensors="sensors" :error="environmentError" @update:selected-section="$emit('update:selectedSection',$event)" @configure="$emit('configure-environment')" @refresh="$emit('refresh-environment')" @trend="$emit('trend',$event)" />
          <section class="tn-panel tl-latest"><div><strong><Bell />最近告警 <small>{{recent.length}}</small></strong><button @click="$emit('alerts')">全部记录 ↗</button></div><div v-if="!recent.length" class="te-placeholder">暂无告警</div><button v-for="item in recent" :key="item.id" @click="$emit('alerts')"><i /><strong>{{item.title}}</strong><span>{{item.source_name||'环境测点'}}</span><span>{{timeText(item.occurred_at)}}</span><small>{{alertStates[item.status]}}</small></button></section>
        </aside>
      </div>
    </template>
    <SourceList v-else :sources="sources" :sections="sections" :busy="busy" @configure="edit" @toggle="toggle" @remove="deleting=$event" />
    <div v-if="deleting" class="te-delete-confirm" role="alert"><span>移除 {{deleting.name}} 及其上传文件？告警证据保留。</span><button :disabled="busy" @click="remove">确认移除</button><button @click="deleting=undefined">取消</button></div>
    <CameraEditor v-if="editor" :editing="editing" :sections="sections" @close="editor=false" @saved="refresh" />
  </section>
</template>
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { Bell, Operation, Plus, Refresh, VideoCamera } from '@element-plus/icons-vue';
import CameraTile from './CameraTile.vue';
import CameraEditor from './CameraEditor.vue';
import SourceList from './SourceList.vue';
import EnvironmentPanel from '../environment/EnvironmentPanel.vue';
import { timeText } from '../environment/types';
import type { Section, Sensor } from '../environment/types';
import { useSources } from './useSources';
import * as api from './api';
import { alertStates } from './types';
import type { Alert, Camera } from './types';

defineProps<{mode:'monitor'|'configure';sections:Section[];selectedSection:string;sensors:Sensor[];environmentError:string}>();
const emit=defineEmits<{(e:'configure-environment'|'refresh-environment'|'alerts'):void;(e:'trend',sensor:Sensor):void;(e:'select-camera',camera:Camera):void;(e:'update:selectedSection',id:string):void}>();
const state=useSources(), {data:sources,error,busy,refresh,toggle}=state;
const selected=ref(''), editor=ref(false), editing=ref<Camera>(), deleting=ref<Camera>();
const showSchedule=ref(false), recent=ref<Alert[]>([]), policy=ref({...sources.value.runtime.policy});
const runningCount=computed(()=>sources.value.items.filter(camera=>camera.running).length);
const emptySlots=computed(()=>Math.max(0,4-sources.value.items.length));
watch(()=>sources.value.items,items=>{if(!items.some(camera=>camera.id===selected.value))selected.value=items[0]?.id||'';});
watch(showSchedule,value=>{if(value)policy.value={...sources.value.runtime.policy};});
function select(camera:Camera) {selected.value=camera.id;emit('select-camera',camera);}
function edit(camera?:Camera) {editing.value=camera;editor.value=true;}
async function saveSchedule() {await state.action(()=>api.savePolicy(policy.value));}
async function remove() {
  const camera=deleting.value;
  if(!camera)return;
  await state.action(()=>api.deleteSource(camera.id));
  if(!sources.value.items.some(item=>item.id===camera.id))deleting.value=undefined;
}
let disposed=false, timer:ReturnType<typeof setTimeout>|undefined;
const abort=new AbortController();
async function alerts() {
  try {if(!document.hidden){const data=await api.getAlerts({limit:3},abort.signal);if(!disposed)recent.value=data.items;}}
  catch { /* Source errors are displayed above; the alert page has its own error state. */ }
  finally {if(!disposed)timer=setTimeout(alerts,3000);}
}
onMounted(alerts);
onBeforeUnmount(()=>{disposed=true;abort.abort();clearTimeout(timer);});
</script>
