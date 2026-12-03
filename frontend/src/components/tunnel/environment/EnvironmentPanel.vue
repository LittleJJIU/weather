<template>
  <section class="tn-panel te-panel">
    <div class="tn-panel-title"><h2>环境监测</h2><span>{{sensors.length}} 个测点</span><button @click="$emit('configure')">配置</button></div>
    <div v-if="sections.length" class="te-section-filter">
      <span>监测区段</span>
      <select v-if="sections.length>1" :value="selectedSection" aria-label="监测区段" @change="$emit('update:selectedSection',($event.target as HTMLSelectElement).value)"><option v-for="section in sections" :key="section.id" :value="section.id">{{section.tunnel_name}} · {{section.name}}</option></select>
      <strong v-else>{{sections[0].tunnel_name}} · {{sections[0].name}}</strong>
    </div>
    <div v-if="error" class="te-inline-error" role="alert">{{error}}<button @click="$emit('refresh')">重新连接</button></div>
    <div v-if="!sensors.length" class="te-no-sensors"><span class="te-empty-icon">◌</span><strong>暂无环境测点</strong><button @click="$emit('configure')">配置传感器</button></div>
    <div v-else class="te-sensors">
      <button v-for="sensor in orderedSensors" :key="sensor.id" class="te-sensor" :class="error?'unavailable':sensor.status" @click="$emit('trend',sensor)">
        <div class="te-sensor-top"><span>{{sensor.name}}</span><small>{{error?'连接中断':stateNames[sensor.status]}}</small></div>
        <div class="te-reading"><strong>{{numberText(sensor.value)}}</strong><span>{{sensor.unit}}</span></div>
        <div class="te-sensor-bottom"><span>{{sensor.recorded_at?new Date(sensor.recorded_at).toLocaleTimeString('zh-CN',{hour12:false}):'尚无读数'}}</span><span>趋势 ↗</span></div>
      </button>
    </div>
  </section>
</template>
<script setup lang="ts">
import { computed } from 'vue';
import { numberText, stateNames } from './types';
import type { Section, Sensor } from './types';
const props=defineProps<{sections:Section[];selectedSection:string;sensors:Sensor[];error:string}>();
const priority={abnormal:0,pending:1,invalid:2,stale:3,offline:3,normal:4,no_data:5,disabled:6};
const orderedSensors=computed(()=>[...props.sensors].sort((a,b)=>priority[a.status]-priority[b.status]||a.name.localeCompare(b.name,'zh-CN')));
defineEmits<{(e:'configure'):void;(e:'refresh'):void;(e:'trend',sensor:Sensor):void;(e:'update:selectedSection',id:string):void}>();
</script>
