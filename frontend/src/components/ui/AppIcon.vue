<script setup lang="ts">
defineProps<{ name: 'copy' | 'download' | 'share' | 'image' | 'refresh' | 'wand' | 'search' | 'chevron' | 'plus' | 'filter' | 'logout' | 'edit' | 'trash' | 'camera' | 'pin' | 'map' | 'jump' | 'save' | 'back' | 'close' | 'more' | 'book-in' | 'mic' }>()
const paths = {
  share: 'M12 15V3m-4 4 4-4 4 4M5 11v9h14v-9',
  download: 'M12 3v12m-4-4 4 4 4-4M4 16v5h16v-5',
  copy: 'M9 9h12v12H9zM15 6V3H3v12h3',
  mic: 'M10 6a3 3 0 1 1 6 0v6a3 3 0 1 1-6 0ZM6 11v1a7 7 0 0 0 14 0v-1m-7 8v4m-3 0h6',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  map: 'm3 6 6-3 8 3 6-3v17l-6 3-8-3-6 3ZM9 3v17M17 6v17',
  'book-in': 'M20 12v9H6a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3h2M3 18a3 3 0 0 1 3-3h14M14 2v9m-4-4 4 4 4-4',
  jump: 'M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14 21 3',
  save: 'M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h12l4 4v12a2 2 0 0 1-2 2ZM17 21v-8H7v8M7 3v5h8V3',
  back: 'M19 12H5m7-7-7 7 7 7',
  close: 'M6 6l12 12M18 6 6 18',
  image: 'M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM3 16l6-6 5 5 3-3 4 4M16 7h.01',
  refresh: 'M20 7v5h-5M4 17v-5h5M6.1 7a7 7 0 0 1 11.6-1L20 9M4 15l2.3 3A7 7 0 0 0 18 17',
  wand: 'm4 20 12-12 4 4L8 24M14 10l4 4M5 3v4M3 5h4M17 1v4M15 3h4M22 17v4M20 19h4',
  search: 'M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z',
  chevron: 'm6 9 6 6 6-6',
  plus: 'M12 5v14M5 12h14',
  filter: 'M4 6h16M7 12h10M10 18h4',
  logout: 'M10 4H5v16h5M10 12h12m-5-5 5 5-5 5',
  edit: 'M12 20h9M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5Z',
  trash: 'M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2',
  camera: 'M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2v11ZM16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',
  pin: 'M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0ZM15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'
}
</script>
<template><svg viewBox="0 0 26 26" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="paths[name]" /></svg></template>
<style scoped src="./AppIcon.css"></style>
