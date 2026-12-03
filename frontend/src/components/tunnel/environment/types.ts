export type SensorKind = 'temperature' | 'humidity' | 'dust' | 'illuminance' | 'gas';
export type SensorState = 'normal' | 'abnormal' | 'pending' | 'no_data' | 'stale' | 'offline' | 'disabled' | 'invalid';
export interface SectionInput { name: string; tunnel_name: string; location: string; camera_ids: string[] }
export interface Section extends SectionInput { id: string }
export interface SensorInput {
  section_id: string; name: string; kind: SensorKind; unit: string; enabled: boolean;
  lower_limit: number | null; upper_limit: number | null;
  duration_seconds: number; stale_seconds: number; offline_seconds: number;
}
export interface Sensor extends SensorInput {
  id: string; value: number | null; recorded_at: string | null; received_at: string | null;
  status: SensorState; abnormal_since: string | null;
}
export interface Snapshot {
  sections: Section[]; sensors: Sensor[]; can_manage: boolean; server_time: string;
  catalog: {kind: SensorKind; name: string; units: string[]}[];
}
export interface History {
  sensor: Sensor; start: string; end: string; bucket_seconds: number; raw_count: number;
  points: {time: string; value: number | null; min: number | null; max: number | null; count: number; invalid_count: number}[];
}
export const stateNames: Record<SensorState,string> = {
  normal:'正常', abnormal:'异常', pending:'持续核验', no_data:'暂无数据', stale:'数据过期',
  offline:'设备离线', disabled:'已停用', invalid:'读数无效',
};
export const kindNames: Record<SensorKind,string> = {temperature:'温度',humidity:'湿度',dust:'粉尘',illuminance:'光照度',gas:'气体'};
export function numberText(value: number | null) { return value === null ? '—' : new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2}).format(value); }
export function timeText(value: string | null) { return value ? new Date(value).toLocaleString('zh-CN',{hour12:false}) : '尚无读数'; }
export function errorText(error: any): string {
  if (error instanceof SyntaxError) return '读数文件不是有效的 JSON';
  const detail = error.response?.data?.detail;
  return typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map(item=>item.msg).join('；') : '环境数据连接失败';
}
