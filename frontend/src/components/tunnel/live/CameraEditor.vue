<template>
  <div class="tl-dialog-mask" @click.self="close">
    <section ref="editorHost" class="tl-editor" role="dialog" aria-modal="true" aria-label="视频源配置" @keydown="keydown">
      <header class="tl-editor-header"><div class="tl-editor-icon"><VideoCamera /></div><div><h2>{{editing?'视频源配置':'接入视频源'}}</h2><span>{{editing?.name||'新增监测通道'}}</span></div><button type="button" :disabled="busy" @click="close" aria-label="关闭视频源配置"><Close /></button></header>
      <nav class="tl-editor-tabs" aria-label="视频源配置分类"><button v-for="item in tabs" :key="item.id" type="button" :class="{active:tab===item.id}" :aria-pressed="tab===item.id" @click="tab=item.id"><component :is="item.icon" />{{item.name}}</button></nav>
      <div v-if="error" class="te-message failed" role="alert">{{error}}</div>
      <form class="tl-editor-form" autocomplete="off" @submit.prevent="save" @invalid.capture="showInvalid">
        <div class="tl-editor-body">
          <section v-show="tab==='source'" data-tab="source" class="tl-editor-section">
            <h3>基本信息</h3>
            <div class="tl-form-grid">
              <label>名称<input v-model.trim="name" type="text" name="tunnel-source-label" autocomplete="off" placeholder="如：隧道入口一号" maxlength="80" required /></label>
              <label>所属区段<select v-model="section" aria-label="视频所属区段"><option value="">不关联</option><option v-for="item in sections" :key="item.id" :value="item.id">{{item.tunnel_name}} · {{item.name}}</option></select></label>
            </div>
            <h3>视频接入</h3>
            <template v-if="!editing">
              <div class="tl-source-options" role="group" aria-label="接入方式">
                <label :class="{active:sourceKind==='rtsp'}"><input v-model="sourceKind" type="radio" value="rtsp" /><VideoCamera /><span>网络摄像头</span><i /></label>
                <label :class="{active:sourceKind==='upload'}"><input v-model="sourceKind" type="radio" value="upload" /><FolderOpened /><span>上传视频</span><i /></label>
              </div>
              <label v-if="sourceKind==='rtsp'" class="tl-address">视频地址<input v-model.trim="sourceRef" type="text" name="tunnel-stream-location" placeholder="rtsp://" required autocomplete="off" spellcheck="false" /></label>
              <label v-else class="tl-file-picker"><UploadFilled /><strong>{{file?.name||'选择视频文件'}}</strong><span>{{file?`${(file.size/1024/1024).toFixed(1)} MB`:'支持 MP4、WebM、MOV'}}</span><input type="file" accept="video/mp4,video/webm,video/quicktime" required aria-label="视频文件" @change="chooseFile" /></label>
            </template>
            <div v-else class="tl-source-summary"><component :is="editing.source_kind==='upload'?FolderOpened:VideoCamera" /><div><strong>{{editing.name}}</strong><span>{{editing.source_kind==='upload'?'本地视频':'网络摄像头'}}</span></div><span class="tl-summary-badge">已接入</span></div>
          </section>
          <section v-show="tab==='processing'" data-tab="processing" class="tl-editor-section">
            <h3>处理模式</h3>
            <div class="tl-processing-cards">
              <div><label class="tl-toggle"><MagicStick /><strong>低光增强</strong><input v-model="config.enhance" type="checkbox" role="switch" /></label><label>增强模型<select v-model="config.variant" :disabled="!config.enhance"><option value="easy">轻度低光</option><option value="medium">中度低光</option><option value="difficult">重度低光</option></select></label></div>
              <div><label class="tl-toggle"><Aim /><strong>人员检测</strong><input v-model="config.detect" type="checkbox" role="switch" /></label><label>检测置信度<input v-model.number="config.confidence" type="number" min="0.01" max="0.99" step="0.01" required /></label></div>
            </div>
            <h3>运行参数</h3>
            <div class="tl-form-grid">
              <label>目标帧率<input v-model.number="config.fps" type="number" min="1" max="30" required /></label>
              <label>处理尺寸<select v-model.number="config.maxEdge"><option v-for="v in [640,960,1280,1920]" :key="v" :value="v">{{v}} 像素</option></select></label>
              <label>调度优先级<select v-model.number="config.priority"><option :value="1">普通</option><option :value="2">重点</option><option :value="3">优先</option></select></label>
              <label>连续核验（秒）<input v-model.number="config.rules.confirmSeconds" type="number" min="0.5" max="30" step="0.5" required /></label>
            </div>
          </section>
          <section v-show="tab==='rules'" data-tab="rules" class="tl-editor-section tl-region-layout">
            <div class="tl-region-canvas"><div class="tl-region-heading"><h3>区域画面</h3><button type="button" :disabled="previewBusy||drawing||(!editing&&!file)" @click="loadPreview"><Refresh />{{previewBusy?'正在读取':'读取画面'}}</button></div><div v-if="preview" class="tl-region-frame" :class="{drawing}" @click="point"><img :src="preview.image" alt="区域配置画面" /><TunnelOverlay :regions="config.regions" :draft="draft" /></div><div v-else class="tl-region-empty"><Picture /><span>{{editing?'读取视频源画面后绘制区域':sourceKind==='upload'?'选择视频后读取画面':'接入并启动摄像头后配置区域'}}</span></div></div>
            <TunnelRules v-model="config.rules" :regions="config.regions" :drawing="drawing" :draft="draft" @start="startDrawing" @undo="draft.pop()" @cancel="drawing=false;draft=[]" @save="addRegion" @remove="config.regions=config.regions.filter(r=>r.id!==$event)" @reset="config.rules={...defaultRules(),confirmSeconds:2}" />
          </section>
        </div>
        <footer class="tl-editor-footer"><span>{{config.enhance?'增强已开启':'原始画面'}}<i />{{config.detect?'检测已开启':'仅预览'}}<i />{{config.regions.length}} 个区域</span><button type="button" :disabled="busy" @click="close">取消</button><button class="tn-primary" :disabled="busy||drawing">{{busy?'正在保存':'保存视频源'}}</button></footer>
      </form>
    </section>
  </div>
</template>
<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { Aim, Close, FolderOpened, MagicStick, Picture, Refresh, Setting, UploadFilled, VideoCamera } from '@element-plus/icons-vue';
import TunnelOverlay from '../TunnelOverlay.vue';
import TunnelRules from '../TunnelRules.vue';
import { defaultSettings, defaultRules, validPolygon } from '../types';
import type { Point, Region } from '../types';
import type { Section } from '../environment/types';
import { liveError as errorText } from './types';
import * as api from './api';
import { previewVideo } from './preview';
import type { Camera, LiveConfiguration, Packet } from './types';
import './editor.css';

const props=defineProps<{editing?:Camera;sections:Section[]}>();
const emit=defineEmits<{(e:'close'|'saved'):void}>();
const tabs=[{id:'source',name:'接入信息',icon:VideoCamera},{id:'processing',name:'处理设置',icon:Setting},{id:'rules',name:'区域与规则',icon:Aim}] as const;
const tab=ref<'source'|'processing'|'rules'>('source');
const name=ref(props.editing?.name||''), section=ref(props.editing?.section_id||''), sourceKind=ref('rtsp'), sourceRef=ref(''), file=ref<File>();
const error=ref(''), busy=ref(false), previewBusy=ref(false), preview=ref<Packet>(), drawing=ref(false), draft=ref<Point[]>([]);
const editorHost=ref<HTMLElement>();
const previousFocus=document.activeElement as HTMLElement|null;
const config=ref<LiveConfiguration>(props.editing?JSON.parse(JSON.stringify(props.editing.configuration)):{...defaultSettings(),enhance:true,detect:true,priority:1,rules:{...defaultRules(),confirmSeconds:2},regions:[]});
const abort=new AbortController();
let disposed=false, previewRevision=0;
function close(){if(!busy.value)emit('close');}
function keydown(event:KeyboardEvent){
  if(event.key==='Escape'){event.preventDefault();close();}
  if(event.key!=='Tab')return;
  const controls=Array.from(editorHost.value?.querySelectorAll<HTMLElement>('button,input,select,[tabindex="0"]')||[]).filter(element=>!element.hasAttribute('disabled')&&element.getClientRects().length);
  const first=controls[0],last=controls[controls.length-1];
  if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus();}
  else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus();}
}
function showInvalid(event:Event){
  event.preventDefault();
  const field=event.target as HTMLInputElement, panel=field.closest<HTMLElement>('[data-tab]');
  if(panel)tab.value=panel.dataset.tab as typeof tab.value;
  error.value=field.validationMessage;
  void nextTick(()=>field.focus());
}
function chooseFile(event:Event){
  file.value=(event.target as HTMLInputElement).files?.[0];
  if(file.value&&!name.value)name.value=file.value.name.replace(/\.[^.]+$/,'').slice(0,80);
  previewRevision++;preview.value=undefined;config.value.regions=[];draft.value=[];drawing.value=false;
}
watch(sourceKind,()=>{previewRevision++;preview.value=undefined;file.value=undefined;config.value.regions=[];draft.value=[];drawing.value=false;});
async function loadPreview(){
  if(previewBusy.value)return;
  const revision=++previewRevision;previewBusy.value=true;error.value='';
  try {
    const packet=props.editing?(await api.frame(props.editing.id,abort.signal,true)).packet: file.value?await previewVideo(file.value,abort.signal):undefined;
    if(!disposed&&revision===previewRevision){preview.value=packet||undefined;if(!packet)error.value='请先启动视频源读取画面';}
  } catch(e){if(!disposed&&revision===previewRevision)error.value=props.editing?errorText(e):'视频画面读取失败，请检查文件格式';}
  finally {if(!disposed)previewBusy.value=false;}
}
function point(event:MouseEvent){if(!drawing.value||draft.value.length>=32)return;const bounds=(event.currentTarget as HTMLElement).getBoundingClientRect();draft.value.push({x:(event.clientX-bounds.left)/bounds.width,y:(event.clientY-bounds.top)/bounds.height});}
function startDrawing(){if(!preview.value){error.value='请先读取区域画面';return;}drawing.value=true;draft.value=[];}
function addRegion(value:{name:string;kind:Region['kind']}){if(!validPolygon(draft.value)){error.value='区域边界无效';return;}config.value.regions.push({id:crypto.randomUUID(),...value,points:[...draft.value]});drawing.value=false;draft.value=[];error.value='';}
async function save(){
  if(busy.value||drawing.value)return;
  busy.value=true;error.value='';
  try {
    if(props.editing)await api.updateSource({...props.editing,name:name.value,section_id:section.value||null,configuration:config.value});
    else if(sourceKind.value==='upload'){
      if(!file.value){tab.value='source';error.value='请选择视频文件';return;}
      const created=await api.upload(file.value);
      try{await api.updateSource({...created,name:name.value,section_id:section.value||null,configuration:config.value});}
      catch(e){await api.deleteSource(created.id).catch(()=>{});throw e;}
    }else await api.createSource({name:name.value,section_id:section.value||null,source_kind:sourceKind.value,source_ref:sourceRef.value,configuration:config.value});
    emit('saved');emit('close');
  } catch(e){if(!disposed)error.value=errorText(e);}
  finally {busy.value=false;}
}
onMounted(()=>{editorHost.value?.querySelector<HTMLInputElement>('input')?.focus();if(props.editing)void loadPreview();});
onBeforeUnmount(()=>{disposed=true;abort.abort();previousFocus?.focus();});
</script>
