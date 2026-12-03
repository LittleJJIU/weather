import request from '../../../utils/request';
import type { Alert,Camera,LiveConfiguration,Packet,Policy,Sources } from './types';
const base='/api/v1/tunnel';
export const getSources=(signal:AbortSignal):Promise<Sources>=>request.get(`${base}/sources`,{signal});
export const frame=(id:string,signal:AbortSignal,raw=false):Promise<{packet:Packet|null}>=>request.get(`${base}/sources/${id}/frame`,{params:{raw},signal});
export const createSource=(value:unknown):Promise<Camera>=>request.post(`${base}/sources`,value);
export const updateSource=(camera:Camera):Promise<Camera>=>request.put(`${base}/sources/${camera.id}`,{name:camera.name,section_id:camera.section_id,configuration:camera.configuration});
export const running=(id:string,value:boolean):Promise<Camera>=>request.put(`${base}/sources/${id}/running`,{running:value},{timeout:15000});
export const deleteSource=(id:string)=>request.delete(`${base}/sources/${id}`,{timeout:15000});
export const savePolicy=(value:Policy)=>request.put(`${base}/scheduling`,value);
export function upload(file:File):Promise<Camera>{const body=new FormData();body.append('file',file);return request.post(`${base}/sources/upload`,body,{timeout:120000})}
export const getAlerts=(params:Record<string,unknown>,signal:AbortSignal):Promise<{items:Alert[];total:number}>=>request.get(`${base}/alerts`,{params,signal});
export const updateAlert=(id:string,status:Alert['status'],note:string):Promise<Alert>=>request.put(`${base}/alerts/${id}`,{status,note});
export const deleteAlert=(id:string)=>request.delete(`${base}/alerts/${id}`);
export const getMedia=(url:string,signal:AbortSignal):Promise<Blob>=>request.get(url,{responseType:'blob',timeout:60000,signal});
