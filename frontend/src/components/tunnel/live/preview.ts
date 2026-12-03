import type { Packet } from './types';

/** Read a raw local frame for region editing without uploading or starting inference. */
export function previewVideo(file:File, signal:AbortSignal):Promise<Packet> {
  return new Promise((resolve,reject)=>{
    const video=document.createElement('video'), url=URL.createObjectURL(file);
    const cleanup=()=>{clearTimeout(timer);signal.removeEventListener('abort',cancel);video.onerror=null;video.onloadeddata=null;video.removeAttribute('src');video.load();URL.revokeObjectURL(url);};
    const fail=()=>{cleanup();reject(new Error('Video preview unavailable'));};
    const cancel=()=>{cleanup();reject(new DOMException('Aborted','AbortError'));};
    const timer=setTimeout(fail,10000);
    video.muted=true;video.preload='auto';video.playsInline=true;
    video.onerror=fail;
    video.onloadeddata=()=>{
      try{
        const scale=Math.min(1,1280/video.videoWidth), canvas=document.createElement('canvas');
        canvas.width=Math.round(video.videoWidth*scale);canvas.height=Math.round(video.videoHeight*scale);
        const context=canvas.getContext('2d');if(!context)throw new Error('Canvas unavailable');
        context.drawImage(video,0,0,canvas.width,canvas.height);
        const packet:Packet={image:canvas.toDataURL('image/jpeg',.9),width:canvas.width,height:canvas.height,frameId:0,timestamp:0,enhancementApplied:false,detections:[]};
        cleanup();resolve(packet);
      }catch{fail();}
    };
    signal.addEventListener('abort',cancel,{once:true});
    if(signal.aborted){cancel();return;}
    video.src=url;
  });
}
