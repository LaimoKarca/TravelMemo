<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import AppDialogFrame from '@/components/ui/AppDialogFrame.vue'
import { listPhotos } from '@/api/photos'
import type { Event } from '@/types/travel'
import type { PhotoDTO } from '@/types/photo'
import { textAddress } from '@/utils/maps'
import { shareText, renderShareCard } from './footprintShare'

const props = defineProps<{ event: Event | null }>()
const emit = defineEmits<{ close: [] }>()
const notes = ref('')
const notesCount = computed(() => Array.from(notes.value).length)
const includeAddress = ref(false)
const manualCopy = ref(false)
const content = ref<HTMLElement | null>(null)
watch(() => Boolean(props.event), (visible, _, cleanup) => {
  if (!visible) return
  const layers = [document.documentElement, document.body,
    ...Array.from(document.querySelectorAll<HTMLElement>('.workspace-main, .dialog-card *'))]
    .filter(el => !el.closest('.share-panel') && (el === document.documentElement || el === document.body ||
      el.matches('.workspace-main') || /auto|scroll/.test(getComputedStyle(el).overflowY)))
  const restore = layers.map(el => {
    const { overflowY, overscrollBehaviorY } = el.style
    const top = el.scrollTop
    el.style.overflowY = 'hidden'
    el.style.overscrollBehaviorY = 'none'
    return () => {
      Object.assign(el.style, { overflowY, overscrollBehaviorY })
      el.scrollTop = top
    }
  })
  cleanup(() => restore.forEach(fn => fn()))
}, { immediate: true })
const photos = ref<PhotoDTO[]>([])
const selectedPhoto = ref('')
const loadingPhotos = ref(false)
const photoError = ref('')
const previewActions = ref<HTMLElement | null>(null)
const previewUrl = ref('')
const imageFile = ref<File | null>(null)
const error = ref('')
let copyTimer: ReturnType<typeof setTimeout> | undefined
const notice = ref('')
const rendering = ref(false)
let generation = 0
let photoGeneration = 0
const payload = computed(() => props.event ? {
  place: props.event.place_name,
  date: props.event.date,
  city: props.event.city || '',
  address: includeAddress.value ? textAddress(props.event.address) || '' : '',
  notes: notes.value,
  invitation: window.location.origin + '/'
} : null)
const copyContent = computed(() => payload.value ? shareText(payload.value) : '')
const shareSupported = typeof navigator.share === "function" && typeof navigator.canShare === "function"
const canShareImage = computed(() => {
  if (!imageFile.value || !navigator.share || !navigator.canShare) return false
  try { return navigator.canShare({ files: [imageFile.value] }) } catch { return false }
})
function clearPreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
  imageFile.value = null
}
watch(() => props.event, async event => {
  const seq = ++photoGeneration
  notes.value = event?.notes || ''
  includeAddress.value = false
  selectedPhoto.value = ''
  photos.value = []
  photoError.value = ''
  loadingPhotos.value = Boolean(event)
  if (!event) return
  try {
    const result = await listPhotos({ event_id: event.id })
    if (seq === photoGeneration) photos.value = result.items.filter(p =>
      p.bindings.some(b => b.kind === 'event' && b.target_id === event.id))
  } catch {
    if (seq === photoGeneration) photoError.value = '暫時無法載入可分享的照片。'
  } finally {
    if (seq === photoGeneration) loadingPhotos.value = false
  }
}, { immediate: true })
watch([payload, selectedPhoto], () => {
  manualCopy.value = false
  generation++
  clearPreview()
  error.value = ''
  notice.value = ''
  rendering.value = false
})
async function generate() {
  const data = payload.value
  if (!data || rendering.value) return
  const seq = ++generation
  clearPreview()
  rendering.value = true
  error.value = ''
  notice.value = ''
  let image: ImageBitmap | undefined
  try {
    if (selectedPhoto.value) {
      const photo = photos.value.find(p => p.id === selectedPhoto.value)
      if (!photo) throw new Error('photo unavailable')
      const url = new URL(photo.url || photo.thumbnail_url, window.location.origin)
      if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/v1/photos/')) throw new Error('invalid photo URL')
      const response = await fetch(url, { credentials: 'same-origin', cache: 'no-store' })
      if (!response.ok) throw new Error('photo unavailable')
      image = await createImageBitmap(await response.blob())
    }
    const blob = await renderShareCard(data, image)
    if (seq !== generation || !props.event) return
    imageFile.value = new File([blob], 'TravelMemo.png', { type: 'image/png' })
    previewUrl.value = URL.createObjectURL(blob)
    await nextTick()
    const actions = previewActions.value
    const primary = actions?.querySelector<HTMLButtonElement>('.btn-primary:enabled')
    const downloadButton = actions?.querySelector<HTMLButtonElement>('[data-download]')
    const focusTarget = primary ?? downloadButton
    focusTarget?.focus({ preventScroll: true })
    if (content.value) content.value.scrollTop = content.value.scrollHeight
  } catch {
    if (seq === generation) error.value = '無法產生圖片，請縮短心得或取消照片後再試。'
  } finally {
    image?.close()
    if (seq === generation) rendering.value = false
  }
}
async function shareImage() {
  const file = imageFile.value
  if (!file || !canShareImage.value) return
  try { await navigator.share({ files: [file] }) }
  catch (e) { if (!(e instanceof DOMException && e.name === 'AbortError')) error.value = '系統分享失敗，可改用下載 PNG。' }
}
function download() {
  if (!previewUrl.value) return
  const a = document.createElement('a')
  a.href = previewUrl.value
  a.download = 'TravelMemo.png'
  a.click()
}
async function copy() {
  manualCopy.value = false
  notice.value = error.value = ''
  clearTimeout(copyTimer)
  try {
    await navigator.clipboard.writeText(copyContent.value)
    notice.value = '已複製文字。'
    copyTimer = setTimeout(() => { notice.value = '' }, 2200)
  }
  catch { manualCopy.value = true; error.value = '無法自動複製，請手動選取下方文字。' }
}
onBeforeUnmount(() => { clearTimeout(copyTimer); generation++; photoGeneration++; clearPreview() })
</script>
<template>
  <Teleport to="body">
  <AppDialogFrame panel-class="share-panel" :visible="Boolean(event)" label="分享足跡" initial-focus=".share-close" @close="emit('close')">
    <header class="utility-heading"><h3>分享足跡</h3><button type="button" class="icon-button share-close" aria-label="關閉" title="關閉" @click="emit('close')"><AppIcon name="close" /></button></header>
    <div v-if="event" ref="content" class="share-content">
      <div class="share-place"><strong>{{ event.place_name }}</strong><span>{{ event.date }}{{ event.city ? ' · ' + event.city : '' }}</span></div>
      <label>分享心得<textarea v-model="notes" class="form-input" rows="4" aria-describedby="share-notes-count" /></label>
      <p id="share-notes-count" :class="{ 'share-limit': notesCount > 1000 }">圖片心得 {{ notesCount }}／1,000 字<span v-if="notesCount > 1000">。請縮短摘要或改用複製文字。</span></p>
      <label class="share-toggle" v-if="textAddress(event.address)"><input v-model="includeAddress" type="checkbox"> 包含詳細地址</label>
      <label>照片
        <select v-model="selectedPhoto" class="form-input" :disabled="loadingPhotos">
          <option value="">不包含照片</option>
          <option v-for="(photo, i) in photos" :key="photo.id" :value="photo.id">{{ photo.caption || '照片 ' + (i+1) }}</option>
        </select>
      </label>
      <p v-if="photoError" role="status">{{ photoError }}</p>
      <button type="button" class="btn btn-primary" :disabled="rendering || notesCount > 1000" @click="generate">{{ rendering ? '正在產生…' : '產生分享圖片' }}</button>
      <img v-if="previewUrl" :src="previewUrl" class="share-preview" alt="實際匯出的 PNG 預覽">
      <p v-if="notice" role="status">{{ notice }}</p><p v-if="error" role="alert">{{ error }}</p>
      <textarea v-if="manualCopy" aria-label="手動複製文字" class="form-input" readonly rows="4" :value="copyContent" />
    </div>
    <footer v-if="event" ref="previewActions" class="dialog-icon-actions share-actions">
      <button type="button" class="btn btn-secondary" aria-label="複製分享文字" @click="copy"><AppIcon name="copy" />複製文字</button>
      <button type="button" class="btn btn-secondary" :disabled="!imageFile" data-download @click="download"><AppIcon name="download" />下載 PNG</button>
      <button v-if="shareSupported" type="button" class="btn btn-primary" :disabled="!canShareImage" @click="shareImage"><AppIcon name="share" />分享圖片</button>
    </footer>
  </AppDialogFrame>
  </Teleport>
</template>
<style scoped src="./FootprintShare.css"></style>
