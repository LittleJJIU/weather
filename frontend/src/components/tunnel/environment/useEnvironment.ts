import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { getSnapshot } from './api';
import { errorText } from './types';
import type { Snapshot } from './types';
export function useEnvironment() {
  const snapshot = ref<Snapshot>({sections:[],sensors:[],catalog:[],can_manage:false,server_time:''});
  const selectedSection = ref(''), error = ref(''), loading = ref(false);
  let disposed=false,queued=false,controller: AbortController | undefined,timer: ReturnType<typeof setTimeout> | undefined;
  const sensors = computed(()=>snapshot.value.sensors.filter(s=>s.section_id===selectedSection.value));
  async function refresh() {
    if(disposed)return;
    if(loading.value){queued=true;return}
    clearTimeout(timer);
    controller = new AbortController(); loading.value=true;
    try {
      const data = await getSnapshot(controller.signal);
      if (disposed) return;
      if(!data||!Array.isArray(data.sections)||!Array.isArray(data.sensors)||!Array.isArray(data.catalog)||typeof data.can_manage!=='boolean')throw new Error('环境数据格式无效');
      snapshot.value=data; error.value='';
      if (!data.sections.some(s=>s.id===selectedSection.value)) selectedSection.value=data.sections[0]?.id||'';
    } catch(e) { if(!disposed) error.value=errorText(e); }
    finally {
      loading.value=false;
      if(!disposed&&queued){queued=false;void refresh()}
      else if(!disposed&&!document.hidden) timer=setTimeout(refresh,5000);
    }
  }
  function selectCamera(id: string) {
    const section=snapshot.value.sections.find(s=>s.camera_ids.includes(id));
    if(section) selectedSection.value=section.id;
  }
  function visibility() { clearTimeout(timer); if(!document.hidden) void refresh(); }
  onMounted(()=>{void refresh();document.addEventListener('visibilitychange',visibility)});
  onBeforeUnmount(()=>{disposed=true;clearTimeout(timer);controller?.abort();document.removeEventListener('visibilitychange',visibility)});
  return {snapshot,selectedSection,sensors,error,loading,refresh,selectCamera};
}
