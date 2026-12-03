<template>
  <section ref="tile" class="tl-camera" :class="{selected}" @click="$emit('select',camera)">
    <header><VideoCamera /><strong>{{camera.name}}</strong><span class="tl-state" :class="{online:runtime?.online}"><i />{{cameraStates[runtime?.status||'stopped']||'已停止'}}</span><button v-if="canManage" :disabled="busy" @click.stop="$emit('configure',camera)" :aria-label="`配置${camera.name}`"><Setting /></button><button @click.stop="fullscreen" :aria-label="`全屏查看${camera.name}`"><FullScreen /></button></header>
    <div class="tl-camera-image" ref="frameHost">
      <div v-if="packet" class="tl-image-content" :style="imageStyle">
      <img v-if="packet" :src="packet.image" alt="摄像头画面" />
      <TunnelDetections v-if="packet&&camera.configuration.detect&&runtime?.online" :detections="packet.detections" :width="packet.width" :height="packet.height" />
      <TunnelOverlay v-if="packet" :regions="camera.configuration.regions" :draft="[]" />
      </div>
      <span v-if="!packet" class="tl-camera-empty">{{camera.running?'正在读取画面':'视频源已停止'}}</span>
      <span v-if="error||runtime?.error" class="tl-camera-error">{{error||runtime?.error}}</span>
    </div>
    <footer><span>{{camera.configuration.enhance?packet?.enhancementApplied?'增强':'增强准备中':'原始'}} · {{camera.configuration.detect?'检测开启':'仅预览'}}</span><span>分配 {{runtime?.allocated_fps?.toFixed(1)||'0'}} · 实际 {{runtime?.actual_fps?.toFixed(1)||'0'}} 帧/秒</span><button v-if="canManage" :disabled="busy" @click.stop="$emit('toggle',camera)">{{camera.running?'停止':'启动'}}</button></footer>
  </section>
</template>
<script setup lang="ts">
import { computed,onBeforeUnmount,onMounted,ref } from 'vue';
import { FullScreen, Setting, VideoCamera } from '@element-plus/icons-vue';
import TunnelDetections from '../TunnelDetections.vue';
import TunnelOverlay from '../TunnelOverlay.vue';
import { frame } from './api';
import { cameraStates } from './types';
import type { Camera,Packet,Runtime } from './types';
const props=defineProps<{camera:Camera;runtime?:Runtime;selected:boolean;canManage:boolean;busy:boolean}>();
defineEmits<{(e:'select'|'configure'|'toggle',camera:Camera):void}>();
const packet=ref<Packet>(),error=ref(''),frameHost=ref<HTMLElement>(),tile=ref<HTMLElement>();
async function fullscreen(){try{if(document.fullscreenElement===tile.value)await document.exitFullscreen();else await tile.value?.requestFullscreen();}catch{error.value='浏览器未允许全屏显示';}}
const bounds=ref({width:0,height:0});let observer:ResizeObserver;
let visibilityObserver:IntersectionObserver,visible=true;
const imageStyle=computed(()=>{const ratio=packet.value?packet.value.width/packet.value.height:16/9;const width=Math.min(bounds.value.width,bounds.value.height*ratio);return{width:`${width}px`,height:`${width/ratio}px`}});
let disposed=false,controller:AbortController|undefined,timer:ReturnType<typeof setTimeout>|undefined;
async function poll(){
  if(disposed)return;
  if(visible&&!document.hidden&&(props.camera.running||props.runtime?.status==='ended')){
    controller=new AbortController();
    try{const data=await frame(props.camera.id,controller.signal);if(!disposed){packet.value=data.packet||undefined;error.value=''}}catch(e){if(!disposed&&!controller.signal.aborted)error.value='画面连接中断'}
  }
  if(!disposed)timer=setTimeout(poll,document.hidden?1000:125);
}
onMounted(()=>{
  observer=new ResizeObserver(entries=>{bounds.value={width:entries[0].contentRect.width,height:entries[0].contentRect.height};});
  if(frameHost.value)observer.observe(frameHost.value);
  visibilityObserver=new IntersectionObserver(entries=>{visible=entries[0].isIntersecting;if(!visible)controller?.abort();},{root:tile.value?.closest('.tl-grid-scroll')});
  if(frameHost.value)visibilityObserver.observe(frameHost.value);
  void poll();
});
onBeforeUnmount(()=>{disposed=true;controller?.abort();clearTimeout(timer);observer?.disconnect();visibilityObserver?.disconnect();});
</script>
