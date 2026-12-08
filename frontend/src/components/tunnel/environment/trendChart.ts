import type { EChartsCoreOption } from 'echarts/core';
import type { History } from './types';

/** Build a truthful aggregate curve: missing periods remain visible as gaps. */
export function trendOptions(history: History): EChartsCoreOption {
  const { sensor } = history;
  const limits: { yAxis: number; name: string }[] = [];
  if (sensor.lower_limit !== null) limits.push({ yAxis: sensor.lower_limit, name: '下限' });
  if (sensor.upper_limit !== null) limits.push({ yAxis: sensor.upper_limit, name: '上限' });

  const data: [number, number | null][] = [];
  let previous = 0;
  const maximumGap = Math.max(sensor.stale_seconds * 1000, history.bucket_seconds * 2000);
  for (const point of history.points) {
    const time = Date.parse(point.time);
    if (previous && time - previous > maximumGap) data.push([previous + 1, null]);
    data.push([time, point.value]);
    previous = time;
  }

  return {
    animation: false,
    textStyle: { color: '#a8cceb' },
    grid: { top: 35, right: 45, bottom: 45, left: 55 },
    tooltip: { trigger: 'axis' },
    xAxis: {
      type: 'time',
      axisLabel: { color: '#9bc2e7' },
      axisLine: { lineStyle: { color: '#3e6c9e' } },
    },
    yAxis: {
      type: 'value', scale: true, name: sensor.unit,
      min: (range: { min: number }) => Math.min(range.min, sensor.lower_limit ?? range.min),
      max: (range: { max: number }) => Math.max(range.max, sensor.upper_limit ?? range.max),
      splitLine: { lineStyle: { color: '#35628c' } },
    },
    dataZoom: [{ type: 'inside' }],
    series: [{
      type: 'line', data, showSymbol: false, connectNulls: false,
      lineStyle: { color: '#55caff', width: 2 },
      markLine: {
        silent: true, symbol: 'none', data: limits,
        lineStyle: { color: '#ffbc6b' }, label: { formatter: '{b}: {c}' },
      },
    }],
  };
}
