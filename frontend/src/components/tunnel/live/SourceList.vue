<template>
  <div class="tn-panel tl-source-list">
    <table>
      <thead><tr><th>视频源</th><th>所属区段</th><th>运行状态</th><th>处理模式</th><th>目标帧率</th><th>防护区域</th><th>操作</th></tr></thead>
      <tbody>
        <tr v-for="camera in sources.items" :key="camera.id">
          <td><div class="tl-source-name"><VideoCamera /><div><strong>{{camera.name}}</strong><small>{{camera.source_kind==='upload'?'本地视频':'网络摄像头'}}</small></div></div></td>
          <td>{{sections.find(section=>section.id===camera.section_id)?.name||'未关联'}}</td>
          <td><span class="tl-state" :class="{online:sources.runtime.cameras[camera.id]?.online}"><i />{{cameraStates[sources.runtime.cameras[camera.id]?.status||'stopped']||'已停止'}}</span></td>
          <td><div class="tl-mode-tags"><span v-if="camera.configuration.enhance">低光增强</span><span v-if="camera.configuration.detect">人员检测</span><span v-if="!camera.configuration.enhance&&!camera.configuration.detect">原始预览</span></div></td>
          <td>{{camera.configuration.fps}} <small>帧/秒</small></td>
          <td>{{camera.configuration.regions.length}} 个</td>
          <td><div v-if="sources.can_manage" class="tl-row-actions"><button :disabled="busy" @click="$emit('configure',camera)">配置</button><button :disabled="busy" @click="$emit('toggle',camera)">{{camera.running?'停止':'启动'}}</button><button class="tl-danger" :disabled="busy" @click="$emit('remove',camera)">移除</button></div><span v-else>只读</span></td>
        </tr>
        <tr v-if="!sources.items.length"><td colspan="7" class="te-placeholder">尚未接入视频源</td></tr>
      </tbody>
    </table>
  </div>
</template>
<script setup lang="ts">
import { VideoCamera } from '@element-plus/icons-vue';
import { cameraStates } from './types';
import type { Camera, Sources } from './types';
import type { Section } from '../environment/types';
defineProps<{sources:Sources;sections:Section[];busy:boolean}>();
defineEmits<{(e:'configure'|'toggle'|'remove',camera:Camera):void}>();
</script>
