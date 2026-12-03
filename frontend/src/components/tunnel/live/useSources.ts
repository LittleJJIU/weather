import { onBeforeUnmount,onMounted,ref } from 'vue';
import * as api from './api';
import { liveError as errorText } from './types';
import type { Camera,Sources } from './types';
export function useSources(){
  const data=ref<Sources>({items:[],can_manage:false,runtime:{scope:'tunnel',policy:{automatic:true,utilization:.9,manual_fps:20},cameras:{}}});
  const error=ref(''),busy=ref(false);let timer:ReturnType<typeof setTimeout>|undefined,controller:AbortController|undefined,disposed=false,loading=false,queued=false;
  async function refresh(){
    if(disposed)return;if(loading){queued=true;return}loading=true;clearTimeout(timer);controller=new AbortController();
    try{const result=await api.getSources(controller.signal);if(!disposed){data.value=result;error.value=''}}catch(e){if(!disposed)error.value=errorText(e)}
    finally{loading=false;if(!disposed&&queued){queued=false;void refresh()}else if(!disposed&&!document.hidden)timer=setTimeout(refresh,2000)}
  }
  async function action(operation:()=>Promise<unknown>){if(busy.value)return;busy.value=true;try{await operation();await refresh()}catch(e){error.value=errorText(e)}finally{busy.value=false}}
  const toggle=(camera:Camera)=>action(()=>api.running(camera.id,!camera.running));
  function visibility(){clearTimeout(timer);if(!document.hidden)void refresh()}
  onMounted(()=>{void refresh();document.addEventListener('visibilitychange',visibility)});
  onBeforeUnmount(()=>{disposed=true;controller?.abort();clearTimeout(timer);document.removeEventListener('visibilitychange',visibility)});
  return{data,error,busy,refresh,action,toggle};
}
