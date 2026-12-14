<template>
  <div class="tunnel-page">
    <header class="tn-header">
      <div class="tn-heading"><Lock /><h1>隧道防护</h1></div>
      <nav class="tn-tabs" aria-label="隧道防护页面">
        <button :class="{active:page==='live'}" @click="page='live'"><VideoCamera />防护监测</button>
        <button :class="{active:page==='settings'}" @click="openSettings('sources')"><Setting />接入配置</button>
        <button :class="{active:page==='alerts'}" @click="page='alerts'"><Bell />告警记录</button>
      </nav>
      <div class="tn-header-actions">
        <span :class="['tn-status',{online:status?.enhancementReady}]">{{status?.enhancementReady?'增强服务正常':'增强服务未连接'}}</span>
        <span :class="['tn-status',{online:status?.detectorReady}]">{{status?.detectorReady?'检测服务正常':'检测服务未连接'}}</span>
        <button @click="refreshStatus" aria-label="刷新服务状态"><Refresh /></button>
      </div>
    </header>
    <div v-if="error" class="tn-error" role="alert">{{error}}<button @click="error=''" aria-label="关闭错误">×</button></div>
    <nav v-if="page==='settings'" class="te-config-tabs" aria-label="配置分类">
      <button :class="{active:configTab==='sources'}" @click="configTab='sources'">视频源</button>
      <button :class="{active:configTab==='environment'}" @click="openSettings('environment')">环境设备</button>
    </nav>
    <LiveMonitoring
      v-if="page==='live'||page==='settings'&&configTab==='sources'"
      :mode="page==='live'?'monitor':'configure'" :sections="snapshot.sections" :sensors="sensors" :environment-error="environmentError"
      v-model:selected-section="selectedSection"
      @configure-environment="openSettings('environment')" @refresh-environment="environment.refresh"
      @trend="trendSensorId=$event.id" @alerts="page='alerts'" @select-camera="selectCamera"
    />
    <EnvironmentSettings v-if="page==='settings'&&configTab==='environment'" :snapshot="snapshot" :cameras="registeredCameras" :error="environmentError" @refresh="environment.refresh" />
    <AlertRecords v-if="page==='alerts'" :sections="snapshot.sections" :can-manage="snapshot.can_manage" />
    <EnvironmentTrend v-if="trendSensor" :sensor="trendSensor" @close="trendSensorId=''" />
  </div>
</template>
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { Bell, Lock, Refresh, Setting, VideoCamera } from '@element-plus/icons-vue';
import EnvironmentSettings from './environment/EnvironmentSettings.vue';
import EnvironmentTrend from './environment/EnvironmentTrend.vue';
import { useEnvironment } from './environment/useEnvironment';
import LiveMonitoring from './live/LiveMonitoring.vue';
import AlertRecords from './live/AlertRecords.vue';
import { getSources } from './live/api';
import type { Camera } from './live/types';
import { getTunnelStatus } from './api';
import type { TunnelStatus } from './types';
import './tunnel.css';
import './environment/environment.css';
import './live/live.css';

const props=defineProps<{ initialTab?: string }>();
const environment=useEnvironment();
const { snapshot, selectedSection, sensors, error:environmentError }=environment;
const page=ref<'live'|'settings'|'alerts'>('live');
const configTab=ref<'sources'|'environment'>('sources');
const trendSensorId=ref(''), status=ref<TunnelStatus>(), error=ref('');
const trendSensor=computed(()=>snapshot.value.sensors.find(sensor=>sensor.id===trendSensorId.value));
const registeredCameras=ref<{id:string;name:string}[]>([]);
const controller=new AbortController();
let disposed=false;

async function refreshStatus() {
  try { const result=await getTunnelStatus(); if(!disposed){status.value=result;error.value='';} }
  catch { if(!disposed){status.value=undefined;error.value='处理服务连接失败';} }
}
async function openSettings(tab:'sources'|'environment') {
  page.value='settings';configTab.value=tab;
  if(tab!=='environment')return;
  try {
    const result=await getSources(controller.signal);
    if(!disposed)registeredCameras.value=result.items.map(item=>({id:`tunnel:${item.id}`,name:item.name}));
  } catch { if(!disposed)error.value='隧道视频源列表读取失败'; }
}
function selectCamera(camera:Camera) {
  if(camera.section_id)selectedSection.value=camera.section_id;
  else environment.selectCamera(`tunnel:${camera.id}`);
}
onMounted(() => {
  if (props.initialTab === 'alerts') page.value = 'alerts';
  if (props.initialTab === 'sources' || props.initialTab === 'environment') void openSettings(props.initialTab);
  void refreshStatus();
});
onBeforeUnmount(()=>{disposed=true;controller.abort();});
</script>
