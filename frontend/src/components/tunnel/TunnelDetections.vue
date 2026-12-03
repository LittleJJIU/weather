<template>
  <svg class="tn-detections" :viewBox="`0 0 ${width} ${height}`" preserveAspectRatio="none" aria-hidden="true">
    <g v-for="(item,i) in detections" :key="i" :style="{color:detectionColor(item.class_name)}">
      <rect
        :x="item.bbox[0]"
        :y="item.bbox[1]"
        :width="item.bbox[2]-item.bbox[0]"
        :height="item.bbox[3]-item.bbox[1]"
      />
      <text :x="item.bbox[0]+3" :y="labelY(item)" :font-size="fontSize">
        {{detectionName(item.class_name)}} {{Math.round(item.score*100)}}%
      </text>
    </g>
  </svg>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { detectionColor, detectionName } from './types';
import type { Detection } from './types';
const props = defineProps<{ detections: Detection[]; width: number; height: number }>();
const fontSize = computed(() => Math.max(16, props.width / 70));
function labelY(item: Detection) {
  // Put PPE labels inside their own boxes so they do not cover the person's
  // label when the helmet and person share nearly the same top edge.
  const y = item.class_name === 'person' ? item.bbox[1] - 5 : item.bbox[1] + fontSize.value + 3;
  return Math.max(fontSize.value, Math.min(props.height - 3, y));
}
</script>

<style scoped>
.tn-detections { position:absolute;inset:0;width:100%;height:100%;pointer-events:none }
rect { fill:none;stroke:currentColor;stroke-width:2.5;vector-effect:non-scaling-stroke }
text { fill:currentColor;font-family:sans-serif;paint-order:stroke;stroke:#102d52;stroke-width:3;stroke-linejoin:round }
</style>
