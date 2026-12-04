<script setup lang="ts">
import { computed } from 'vue'
import type { TemporalEvidence } from '@/types/temporalEvidence'

const props = defineProps<{ evidence: TemporalEvidence }>()
const path = computed(() => [...props.evidence.steps, ...(props.evidence.end_steps?.slice(1) ?? [])])
</script>

<template>
  <details class="temporal-path" @click.stop>
    <summary>{{ evidence.source === 'NEXT' ? '已驗證的相鄰足跡' : '手記記錄順序' }} · {{ path.length - 1 }} 站</summary>
    <ol>
      <li v-for="step in path" :key="step.event_id">
        {{ step.place_name }} <time :datetime="step.date">{{ step.date }}</time>
      </li>
    </ol>
  </details>
</template>

<style scoped src="./TemporalPath.css"></style>
