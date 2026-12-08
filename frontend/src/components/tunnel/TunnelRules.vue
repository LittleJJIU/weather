<template>
  <section class="tn-panel tn-rules">
    <div class="tn-panel-title">
      <h2>防护规则</h2>
      <button type="button" @click="$emit('reset')">恢复默认</button>
    </div>
    <label v-for="item in ruleItems" :key="item.key" class="tn-rule">
      <span>{{ item.label }}</span>
      <input
        type="checkbox"
        :checked="modelValue[item.key]"
        @change="setRule(item.key,($event.target as HTMLInputElement).checked)"
      />
    </label>
    <label class="tn-field">滞留时间（秒）<input type="number" min="1" max="600" :value="modelValue.dwellSeconds" @change="setNumber('dwellSeconds',$event)" /></label>
    <label class="tn-field">告警冷却（秒）<input type="number" min="1" max="3600" :value="modelValue.cooldown" @change="setNumber('cooldown',$event)" /></label>
    <div class="tn-panel-title tn-divider">
      <h2>防护区域 <small>{{ regions.length }}/20</small></h2>
      <button type="button" :disabled="drawing || regions.length>=20" @click="$emit('start')">新建区域</button>
    </div>
    <div v-if="drawing" class="tn-region-editor">
      <input v-model="regionName" placeholder="区域名称" maxlength="40" />
      <select v-model="regionKind" aria-label="区域类型">
        <option value="danger">禁入区域</option>
        <option value="work">作业区域</option>
      </select>
      <div class="tn-region-actions">
        <button type="button" :disabled="!draft.length" @click="$emit('undo')">撤销</button>
        <button type="button" @click="$emit('cancel')">取消</button>
        <button type="button"
          class="tn-primary"
          :disabled="draft.length<3 || !regionName.trim()"
          @click="$emit('save',{name:regionName.trim(),kind:regionKind})"
        >完成</button>
      </div>
      <span class="tn-drawing-count">已选 {{ draft.length }} 个点</span>
    </div>
    <div class="tn-region-list">
      <div v-for="region in regions" :key="region.id">
        <i :class="region.kind" />
        <span>{{ region.name }}<small>{{ region.kind==='danger'?'禁入区域':'作业区域' }}</small></span>
        <button type="button" @click="$emit('remove',region.id)" :aria-label="`删除区域${region.name}`">删除</button>
      </div>
      <div v-if="!regions.length && !drawing" class="tn-empty-small">暂无区域</div>
    </div>
  </section>
</template>
<script setup lang="ts">
import { ref, watch } from 'vue';
import type { Point, ProtectionRules, Region } from './types';
const props = defineProps<{
  modelValue: ProtectionRules;
  regions: Region[];
  drawing: boolean;
  draft: Point[];
}>();
const emit = defineEmits<{
  (e: 'update:modelValue', value: ProtectionRules): void;
  (e: 'start' | 'undo' | 'cancel' | 'reset'): void;
  (e: 'save', value: {
    name: string;
    kind: Region['kind'];
  }): void;
  (e: 'remove', id: string): void;
}>();
const regionName = ref(''), regionKind = ref<Region['kind']>('danger');
const ruleItems = [{ key: 'helmet', label: '安全帽检测' }, { key: 'vest', label: '反光衣检测' }, { key: 'zone', label: '禁入区域告警' }, { key: 'dwell', label: '区域滞留告警' }] as const;
watch(() => props.drawing, value => {
  if (value)
    regionName.value = `区域${props.regions.length + 1}`;
});
function setRule(key: 'helmet' | 'vest' | 'zone' | 'dwell', value: boolean) { emit('update:modelValue', { ...props.modelValue, [key]: value }); }
function setNumber(key: 'dwellSeconds' | 'cooldown', event: Event) {
  const input = event.target as HTMLInputElement, number = Number(input.value);
  const value = Number.isFinite(number) ? Math.round(Math.max(1, Math.min(key === 'cooldown' ? 3600 : 600, number))) : props.modelValue[key];
  input.value = String(value);
  emit('update:modelValue', { ...props.modelValue, [key]: value });
}
</script>
