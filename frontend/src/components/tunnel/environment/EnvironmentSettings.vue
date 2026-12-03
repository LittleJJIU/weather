<template>
  <section class="te-settings">
    <div class="te-settings-toolbar">
      <div><h2>环境设备</h2><span>{{snapshot.sections.length}} 个区段 · {{snapshot.sensors.length}} 个测点</span></div>
      <button @click="$emit('refresh')" :disabled="busy">刷新</button>
      <button @click="downloadFormat" :disabled="!snapshot.sensors.length">上报格式</button>
      <button v-if="snapshot.can_manage" @click="fileInput?.click()" :disabled="busy||!snapshot.sensors.length">导入读数</button>
      <input ref="fileInput" hidden type="file" accept="application/json,.json" @change="importFile" />
    </div>
    <div v-if="message" class="te-message" :class="{failed}" role="status">{{message}}</div>
    <div v-if="error" class="te-message failed" role="alert">{{error}}</div>
    <div class="te-config-grid">
      <section class="tn-panel">
        <div class="tn-panel-title"><h2>隧道区段</h2><button v-if="snapshot.can_manage" @click="editSection()">新增区段</button></div>
        <div class="te-record-list">
          <div v-if="!snapshot.sections.length" class="te-placeholder">尚未配置区段</div>
          <div v-for="item in snapshot.sections" :key="item.id" class="te-record">
            <div><strong>{{item.tunnel_name}} · {{item.name}}</strong><small>{{item.location||'未设置位置'}} · {{item.camera_ids.length}} 路关联摄像头</small></div>
            <template v-if="snapshot.can_manage"><button @click="editSection(item)">编辑</button><button @click="pending={kind:'section',id:item.id}">删除</button></template>
          </div>
        </div>
        <form v-if="snapshot.can_manage" class="te-form" @submit.prevent="submitSection">
          <h3>{{sectionId?'编辑区段':'新增区段'}}</h3>
          <label>隧道名称<input v-model.trim="sectionForm.tunnel_name" required maxlength="80" /></label>
          <label>区段名称<input v-model.trim="sectionForm.name" required maxlength="80" /></label>
          <label>位置描述<input v-model.trim="sectionForm.location" maxlength="200" /></label>
          <fieldset><legend>关联摄像头</legend><div v-if="!cameras.length" class="te-placeholder">暂无可选摄像头</div><label v-for="camera in cameras" :key="camera.id" class="te-check"><input v-model="sectionForm.camera_ids" type="checkbox" :value="camera.id" />{{camera.name}}</label></fieldset>
          <div class="te-form-actions"><button class="tn-primary" :disabled="busy">保存区段</button><button type="button" @click="editSection()">取消编辑</button></div>
        </form>
      </section>
      <section class="tn-panel">
        <div class="tn-panel-title"><h2>传感器测点</h2><button v-if="snapshot.can_manage" @click="editSensor()" :disabled="!snapshot.sections.length">新增测点</button></div>
        <div class="te-record-list">
          <div v-if="!snapshot.sensors.length" class="te-placeholder">尚未配置测点</div>
          <div v-for="item in snapshot.sensors" :key="item.id" class="te-record">
            <div><strong>{{item.name}} <small>{{stateNames[item.status]}}</small></strong><small>{{sectionName(item.section_id)}} · {{kindNames[item.kind]}} · {{item.unit}}</small><code>{{item.id}}</code></div>
            <template v-if="snapshot.can_manage"><button @click="editSensor(item)">编辑</button><button @click="pending={kind:'sensor',id:item.id}">删除</button></template>
          </div>
        </div>
        <form v-if="snapshot.can_manage&&snapshot.sections.length" class="te-form" @submit.prevent="submitSensor">
          <h3>{{sensorId?'编辑测点':'新增测点'}}</h3>
          <div class="te-form-grid">
            <label>所属区段<select v-model="sensorForm.section_id" required aria-label="所属区段"><option v-for="item in snapshot.sections" :key="item.id" :value="item.id">{{item.tunnel_name}} · {{item.name}}</option></select></label>
            <label>测点名称<input v-model.trim="sensorForm.name" required maxlength="80" /></label>
            <label>指标类型<select v-model="sensorForm.kind" aria-label="指标类型" @change="changeKind"><option v-for="item in snapshot.catalog" :key="item.kind" :value="item.kind">{{item.name}}</option></select></label>
            <label>读数单位<select v-model="sensorForm.unit" aria-label="读数单位"><option v-for="unit in units" :key="unit">{{unit}}</option></select></label>
            <label>下限<input v-model="lower" type="number" step="any" placeholder="不限制" /></label>
            <label>上限<input v-model="upper" type="number" step="any" placeholder="不限制" /></label>
            <label>异常持续时间（秒）<input v-model.number="sensorForm.duration_seconds" type="number" required min="0" max="3600" /></label>
            <label>数据过期时间（秒）<input v-model.number="sensorForm.stale_seconds" type="number" required min="5" max="86400" /></label>
            <label>设备离线时间（秒）<input v-model.number="sensorForm.offline_seconds" type="number" required min="10" max="604800" /></label>
            <label class="te-check"><input v-model="sensorForm.enabled" type="checkbox" />启用测点</label>
          </div>
          <div class="te-form-actions"><button class="tn-primary" :disabled="busy">保存测点</button><button type="button" @click="editSensor()">取消编辑</button></div>
        </form>
      </section>
    </div>
    <div v-if="pending" class="te-delete-confirm" role="alert"><span>{{pending.kind==='sensor'?'确认删除测点及其全部历史读数？':'确认删除该区段？'}}</span><button :disabled="busy" @click="remove">确认删除</button><button @click="pending=undefined">取消</button></div>
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import * as api from './api';
import { errorText, kindNames, stateNames } from './types';
import type { Section, SectionInput, Sensor, SensorInput, Snapshot } from './types';
const props=defineProps<{snapshot:Snapshot;cameras:{id:string;name:string}[];error:string}>();
const emit=defineEmits<{(e:'refresh'):void}>();
const busy=ref(false),message=ref(''),failed=ref(false),sectionId=ref(''),sensorId=ref('');
const pending=ref<{kind:'section'|'sensor';id:string}>(),fileInput=ref<HTMLInputElement>();
const sectionForm=ref<SectionInput>({name:'',tunnel_name:'',location:'',camera_ids:[]});
const defaults=():SensorInput=>({section_id:props.snapshot.sections[0]?.id||'',name:'',kind:'temperature',unit:'℃',enabled:true,lower_limit:null,upper_limit:null,duration_seconds:10,stale_seconds:60,offline_seconds:300});
const sensorForm=ref(defaults()),lower=ref<string|number>(''),upper=ref<string|number>('');
const units=computed(()=>props.snapshot.catalog.find(c=>c.kind===sensorForm.value.kind)?.units||[sensorForm.value.unit]);
const sectionName=(id:string)=>props.snapshot.sections.find(s=>s.id===id)?.name||'区段';
watch(()=>props.snapshot.sections,()=>{if(!props.snapshot.sections.some(s=>s.id===sensorForm.value.section_id))sensorForm.value.section_id=props.snapshot.sections[0]?.id||''});
function editSection(item?:Section){sectionId.value=item?.id||'';sectionForm.value=item?{name:item.name,tunnel_name:item.tunnel_name,location:item.location,camera_ids:[...item.camera_ids]}:{name:'',tunnel_name:'',location:'',camera_ids:[]}}
function editSensor(item?:Sensor){sensorId.value=item?.id||'';sensorForm.value=item?{section_id:item.section_id,name:item.name,kind:item.kind,unit:item.unit,enabled:item.enabled,lower_limit:item.lower_limit,upper_limit:item.upper_limit,duration_seconds:item.duration_seconds,stale_seconds:item.stale_seconds,offline_seconds:item.offline_seconds}:defaults();lower.value=item?.lower_limit??'';upper.value=item?.upper_limit??''}
function changeKind(){sensorForm.value.unit=units.value[0];lower.value='';upper.value=''}
async function action(operation:()=>Promise<unknown>,success:string){
  if(busy.value)return;busy.value=true;message.value='';
  try{await operation();failed.value=false;message.value=success;emit('refresh')}catch(e){failed.value=true;message.value=errorText(e)}finally{busy.value=false}
}
async function submitSection(){await action(async()=>{const saved=await api.saveSection(sectionForm.value,sectionId.value);sectionId.value=saved.id},'区段已保存')}
async function submitSensor(){
  const data={...sensorForm.value,lower_limit:lower.value===''?null:Number(lower.value),upper_limit:upper.value===''?null:Number(upper.value)};
  await action(async()=>{const saved=await api.saveSensor(data,sensorId.value);sensorId.value=saved.id},'测点已保存');
}
async function remove(){const item=pending.value;if(!item)return;await action(()=>item.kind==='sensor'?api.deleteSensor(item.id):api.deleteSection(item.id),'已删除');if(!failed.value){pending.value=undefined;editSection();editSensor()}}
async function importFile(event:Event){
  const input=event.target as HTMLInputElement,file=input.files?.[0];input.value='';if(!file)return;
  if(file.size>65536){failed.value=true;message.value='读数文件不能超过 64 KiB';return}
  await action(async()=>api.importReadings(JSON.parse(await file.text())),'读数已导入');
}
function downloadFormat(){
  const body={readings:[{sensor_id:props.snapshot.sensors[0].id,recorded_at:new Date().toISOString(),value:null,quality:'valid'}]};
  const url=URL.createObjectURL(new Blob([JSON.stringify(body,null,2)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download='环境读数格式.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
</script>
