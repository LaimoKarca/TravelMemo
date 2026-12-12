<script setup lang="ts">
import type { DraftSource } from '@/api/memoryDraft'
defineProps<{ items: DraftSource[]; title: string }>()
const emit = defineEmits<{ pick: [item: DraftSource] }>()
</script>

<template>
  <section class="draft-sources" :aria-label="title">
    <h3>{{ title }}</h3>
    <ul>
      <li v-for="item in items" :key="item.source + ':' + item.id">
        <small>{{ item.source === 'trip_draft' ? '手記草稿' : '快速記憶' }}<template v-if="item.date"> · {{ item.date }}</template></small>
        <p v-if="item.state === 'current' && item.text">{{ item.text }}</p>
        <p v-else-if="item.state === 'changed'">草稿已更新。</p>
        <p v-else>草稿已刪除或轉存。</p>
        <button v-if="item.state === 'current'" type="button" class="btn-link" @click="emit('pick', item)">查看草稿</button>
      </li>
    </ul>
  </section>
</template>

<style scoped src="./DraftSources.css"></style>
