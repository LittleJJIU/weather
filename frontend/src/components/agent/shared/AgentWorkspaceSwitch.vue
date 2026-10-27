<script setup lang="ts">
import type { WorkspaceType } from '../../../types/agent'
defineProps<{ workspace: WorkspaceType }>()
const options = [
  { workspace: 'traffic', label: 'Traffic', path: '/agent/traffic' },
  { workspace: 'inspection', label: 'Inspection', path: '/agent/inspection' },
]
</script>

<template>
  <nav class="workspace-switch" aria-label="智能体工作空间">
    <RouterLink v-for="option in options" :key="option.path" :to="option.path"
      :class="{ selected: workspace === option.workspace }"
      :aria-current="workspace === option.workspace ? 'page' : undefined">
      {{ option.label }}
    </RouterLink>
  </nav>
</template>

<style scoped>
.workspace-switch { display: flex; padding: 4px; gap: 4px; background: rgba(0, 30, 80, .42); border: 1px solid var(--meta-primary-dim); border-radius: 10px; }
a { padding: 9px 22px; color: var(--meta-text-sub); text-decoration: none; border: 1px solid transparent; border-radius: 7px; font-weight: 600; transition: background .2s; }
a:hover { background: var(--meta-primary-dim); }
a.selected { color: var(--meta-primary); background: linear-gradient(120deg, rgba(0, 175, 255, .28), rgba(0, 115, 255, .18)); border-color: var(--meta-primary-dim); box-shadow: inset 0 0 16px rgba(0, 170, 255, .12); }
@media (max-width: 600px) { a { padding: 8px 10px; font-size: 13px; } }
</style>
