<template>
  <section class="tl-alerts">
    <header class="tl-toolbar"><h2>告警记录</h2><span>{{total}} 条</span><select v-model="status" aria-label="告警处理状态"><option value="">全部状态</option><option v-for="(name,key) in alertStates" :key="key" :value="key">{{name}}</option></select><select v-model="section" aria-label="告警区段"><option value="">全部区段</option><option v-for="item in sections" :key="item.id" :value="item.id">{{item.tunnel_name}} · {{item.name}}</option></select><button @click="load">刷新</button></header>
    <div v-if="error" class="te-message failed" role="alert">{{error}}</div>
    <div class="tl-alert-layout">
      <div class="tn-panel tl-alert-list"><div v-if="!items.length" class="te-placeholder">暂无告警记录</div><button v-for="item in items" :key="item.id" class="tl-alert-row" :class="{active:selectedId===item.id}" @click="selectedId=item.id"><div><strong>{{item.title}}</strong><span>{{alertStates[item.status]}}</span></div><small>{{item.source_name||'环境测点'}} · {{timeText(item.occurred_at)}}</small><small>{{evidenceStates[item.evidence_status]}}</small></button><footer><button :disabled="offset===0" @click="offset=Math.max(0,offset-20)">上一页</button><span>{{Math.floor(offset/20)+1}} / {{Math.max(1,Math.ceil(total/20))}}</span><button :disabled="offset+20>=total" @click="offset+=20">下一页</button></footer></div>
      <section v-if="selected" class="tn-panel tl-alert-detail">
        <header><div><h2>{{selected.title}}</h2><span>{{timeText(selected.occurred_at)}} · {{selected.source_name||'环境测点'}}</span></div><span>{{alertStates[selected.status]}}</span></header>
        <video v-if="video" :src="video" controls playsinline preload="metadata" />
        <div v-else class="te-placeholder">{{mediaLoading?'正在读取证据':evidenceStates[selected.evidence_status]}}</div>
        <div v-if="snapshot" class="tl-alert-snapshot"><img :src="snapshot" alt="告警触发画面" /><svg v-if="selected.details.bbox&&selected.details.frame_size" :viewBox="`0 0 ${selected.details.frame_size.join(' ')}`" preserveAspectRatio="none"><rect :x="selected.details.bbox[0]" :y="selected.details.bbox[1]" :width="selected.details.bbox[2]-selected.details.bbox[0]" :height="selected.details.bbox[3]-selected.details.bbox[1]" /></svg></div>
        <div class="tl-alert-facts"><span v-if="selected.details.track_id">目标编号 <b>{{selected.details.track_id}}</b></span><span v-if="selected.details.source_time!==undefined">视频位置 <b>{{Number(selected.details.source_time).toFixed(2)}} 秒</b></span><span v-if="selected.details.duration_seconds!==undefined">持续 <b>{{Number(selected.details.duration_seconds).toFixed(1)}} 秒</b></span><span v-if="selected.details.sample_count">连续采样 <b>{{selected.details.sample_count}}</b></span><span v-if="selected.details.value!==undefined">读数 <b>{{selected.details.value}} {{selected.details.unit}}</b></span></div>
        <p v-if="selected.evidence_note" class="tl-evidence-note">{{selected.evidence_note}}</p>
        <label class="tl-note">处理备注<textarea v-model="note" maxlength="500" rows="2" /></label>
        <div class="te-form-actions"><button class="tn-primary" :disabled="busy" @click="handle('confirmed')">确认告警</button><button :disabled="busy" @click="handle('ignored')">标记忽略</button><a v-if="video" :href="video" :download="`隧道告警-${selected.id}.mp4`">下载录像</a><button v-if="canManage" :disabled="busy" @click="deleting=!deleting">删除记录</button></div>
        <div v-if="deleting" class="te-delete-confirm"><span>删除记录及证据文件？</span><button :disabled="busy" @click="remove">确认删除</button><button @click="deleting=false">取消</button></div>
      </section>
      <section v-else class="tn-panel te-placeholder">选择记录查看证据与处理结果</section>
    </div>
  </section>
</template>
<script setup lang="ts">
import { computed,onBeforeUnmount,onMounted,ref,watch } from 'vue';
import { timeText } from '../environment/types';
import { liveError as errorText } from './types';
import type { Section } from '../environment/types';
import * as api from './api';
import { alertStates,evidenceStates } from './types';
import type { Alert } from './types';
defineProps<{sections:Section[];canManage:boolean}>();
const items=ref<Alert[]>([]),total=ref(0),offset=ref(0),status=ref(''),section=ref(''),selectedId=ref(''),error=ref(''),busy=ref(false),deleting=ref(false),note=ref('');
const selected=computed(()=>items.value.find(a=>a.id===selectedId.value));
const video=ref(''),snapshot=ref(''),mediaLoading=ref(false);
let disposed=false,loading=false,queued=false,timer:ReturnType<typeof setTimeout>|undefined,controller:AbortController|undefined,mediaAbort:AbortController|undefined,mediaRevision=0;
async function load(){if(disposed)return;if(loading){queued=true;return}loading=true;clearTimeout(timer);controller=new AbortController();try{const result=await api.getAlerts({offset:offset.value,limit:20,status:status.value||undefined,section_id:section.value||undefined},controller.signal);if(!disposed){items.value=result.items;total.value=result.total;error.value=''}}catch(e){if(!disposed)error.value=errorText(e)}finally{loading=false;if(!disposed&&queued){queued=false;void load()}else if(!disposed)timer=setTimeout(load,document.hidden?10000:3000)}}
function clearMedia(){mediaAbort?.abort();for(const value of [video.value,snapshot.value])if(value)URL.revokeObjectURL(value);video.value='';snapshot.value=''}
async function loadMedia(){
  clearMedia();const row=selected.value,current=++mediaRevision;if(!row)return;mediaAbort=new AbortController();mediaLoading.value=true;
  try{for(const [key,url] of [['video',row.video_url],['snapshot',row.snapshot_url]] as const){if(!url)continue;const blob=await api.getMedia(url,mediaAbort.signal);if(current!==mediaRevision||disposed)return;const value=URL.createObjectURL(blob);if(key==='video')video.value=value;else snapshot.value=value}}
  catch(e){if(current===mediaRevision&&!mediaAbort?.signal.aborted)error.value=errorText(e)}finally{if(current===mediaRevision)mediaLoading.value=false}
}
async function handle(value:Alert['status']){if(!selected.value)return;busy.value=true;try{await api.updateAlert(selected.value.id,value,note.value);await load()}catch(e){error.value=errorText(e)}finally{busy.value=false}}
async function remove(){if(!selected.value)return;busy.value=true;try{await api.deleteAlert(selected.value.id);selectedId.value='';deleting.value=false;await load()}catch(e){error.value=errorText(e)}finally{busy.value=false}}
watch([status,section],()=>{offset.value=0;void load()});watch(offset,load);
watch(()=>`${selected.value?.id}:${selected.value?.video_url}:${selected.value?.snapshot_url}`,loadMedia);
watch(selectedId,()=>{note.value=selected.value?.handling_note||'';deleting.value=false});
onMounted(load);onBeforeUnmount(()=>{disposed=true;mediaRevision++;controller?.abort();clearTimeout(timer);clearMedia()});
</script>
