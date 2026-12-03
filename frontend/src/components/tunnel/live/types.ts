import type { FrameResult, ProcessingSettings, ProtectionRules, Region } from '../types';
export interface LiveConfiguration extends ProcessingSettings {
  enhance:boolean;detect:boolean;priority:number;rules:ProtectionRules & {confirmSeconds:number};regions:Region[];
}
export interface Camera {
  id:string;name:string;section_id:string|null;source_kind:'rtsp'|'upload';
  configuration:LiveConfiguration;running:boolean;
}
export interface Runtime {
  status:string;online:boolean;error:string;allocated_fps:number;actual_fps:number;processing_ms:number;frame_age_seconds:number|null;
}
export interface Policy {automatic:boolean;utilization:number;manual_fps:number}
export interface Sources {
  items:Camera[];can_manage:boolean;runtime:{scope:'tunnel';policy:Policy;cameras:Record<string,Runtime>;resources?:{available:boolean;gpus:{index:number;free_mb:number;utilization_percent:number}[]}};
}
export interface Alert {
  id:string;kind:string;title:string;source_id:string|null;source_name:string;section_id:string|null;
  status:'pending'|'confirmed'|'ignored';occurred_at:string;evidence_status:string;evidence_note:string;
  video_url:string|null;snapshot_url:string|null;handling_note:string;handled_at:string|null;
  details:Record<string,any>;
}
export type Packet=Pick<FrameResult,'image'|'width'|'height'|'detections'|'frameId'|'timestamp'|'enhancementApplied'>;
export const cameraStates:Record<string,string>={connecting:'正在连接',running:'运行中',offline:'连接中断',ended:'视频结束',failed:'读取失败',stopped:'已停止'};
export const alertStates={pending:'待处理',confirmed:'已确认',ignored:'已忽略'};
export const evidenceStates:Record<string,string>={waiting:'正在录制',recording:'正在生成',ready:'录像就绪',failed:'生成失败',unavailable:'无关联录像'};
export function liveError(error:any):string {
  const detail=error.response?.data?.detail;
  if(typeof detail==='string')return detail;
  if(Array.isArray(detail))return detail.map(item=>item.msg).join('；');
  return error.code==='ECONNABORTED'||error.code==='ETIMEDOUT'?'读取隧道数据超时，请重试':'隧道监测服务连接失败';
}
