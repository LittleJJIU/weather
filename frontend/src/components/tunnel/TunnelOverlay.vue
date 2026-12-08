<template>
  <svg class="tunnel-overlay" viewBox="0 0 1000 562.5" preserveAspectRatio="none" aria-hidden="true">
    <g v-for="region in regions" :key="region.id" :class="region.kind">
      <polygon :points="coordinates(region.points)" />
      <text :x="region.points[0].x*1000+5" :y="Math.max(18,region.points[0].y*562.5-8)">{{ region.name }}</text>
    </g>
    <polyline v-if="draft.length" class="region-draft" :points="coordinates(draft)" />
    <circle v-for="(point,i) in draft" :key="i" :cx="point.x*1000" :cy="point.y*562.5" r="4" />
  </svg>
</template>
<script setup lang="ts">
import type { Point, Region } from './types';
defineProps<{
  regions: Region[];
  draft: Point[];
}>();
const coordinates = (points: Point[]) => points.map(p => `${p.x * 1000},${p.y * 562.5}`).join(' ');
</script>
<style scoped>
.tunnel-overlay { position:absolute;inset:0;width:100%;height:100%;pointer-events:none }
polygon { fill:#fbbf2418;stroke:#fbbf24;stroke-width:1.5;vector-effect:non-scaling-stroke;stroke-dasharray:6 4 }
.work polygon { fill:#38bdf818;stroke:#38bdf8 }
text { fill:white;font:17px sans-serif;paint-order:stroke;stroke:#122d58;stroke-width:4;stroke-linejoin:round }
.region-draft { fill:#38bdf820;stroke:#7dd3fc;stroke-width:2;vector-effect:non-scaling-stroke }
circle { fill:#7dd3fc;stroke:#17416f;stroke-width:2 }
</style>
