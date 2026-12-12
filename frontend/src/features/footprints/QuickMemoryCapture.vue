<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import AppDialogFrame from '@/components/ui/AppDialogFrame.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import { ApiError } from '@/api/auth'
import { createMemoryDraft, uploadMemoryAudio, type MemoryDraft } from '@/api/memoryDraft'

const props = defineProps<{ transcribeOnly?: boolean }>()
const emit = defineEmits<{ close: []; saved: [draft: MemoryDraft] }>()
const discard = ref(false)
const text = ref('')
const audio = ref<Blob | null>(null)
const playback = ref('')
watch(audio, (blob, _, onCleanup) => {
  playback.value = blob ? URL.createObjectURL(blob) : ''
  const url = playback.value
  if (url) onCleanup(() => URL.revokeObjectURL(url))
})
const recording = ref(false)
const opening = ref(false)
const saving = ref(false)
const elapsed = ref(0)
const error = ref('')
const maxSeconds = 90
const maxBytes = 10 * 1024 * 1024
const choices = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm']
let recorder: MediaRecorder | null = null
let stream: MediaStream | null = null
let timer: ReturnType<typeof setInterval> | undefined
let alive = true
let savedKey: { input: string | Blob; id: string } | undefined
let startedAt = 0

const time = computed(() => `${String(Math.floor(elapsed.value / 60)).padStart(2, '0')}:${String(elapsed.value % 60).padStart(2, '0')}`)
const blocked = computed(() => recording.value || opening.value || saving.value)

function cleanStream() {
  clearInterval(timer)
  stream?.getTracks().forEach(track => track.stop())
  stream = null
}

function stopRecording() {
  if (recorder?.state === 'recording') recorder.stop()
}

function foregroundChanged() {
  if (document.hidden && recording.value) stopRecording()
}

async function startRecording() {
  if (blocked.value || text.value.trim()) return
  error.value = ''
  const mimeType = typeof MediaRecorder === 'undefined' ? '' : choices.find(type => MediaRecorder.isTypeSupported(type))
  if (!navigator.mediaDevices?.getUserMedia || !mimeType) {
    error.value = '這個瀏覽器無法錄音，可以直接輸入文字。'
    return
  }
  opening.value = true
  try {
    const acquired = await navigator.mediaDevices.getUserMedia({ audio: true })
    if (!alive) { acquired.getTracks().forEach(track => track.stop()); return }
    stream = acquired
    const current = new MediaRecorder(acquired, { mimeType })
    const chunks: Blob[] = []
    let size = 0
    let failed = false
    recorder = current
    audio.value = null
    current.ondataavailable = ({ data }) => {
      size += data.size
      if (size <= maxBytes) chunks.push(data)
      else stopRecording()
    }
    for (const track of acquired.getAudioTracks()) track.addEventListener('ended', stopRecording, { once: true })
    current.onerror = () => {
      failed = true
      stopRecording()
      if (alive) {
        recording.value = false
        error.value = '錄音已中斷，可以再錄一次或改用文字。'
      }
      cleanStream()
    }
    current.onstop = () => {
      cleanStream()
      if (!alive) return
      recording.value = false
      if (failed) return
      if (size > maxBytes) error.value = '錄音超過 10 MiB，請錄短一點。'
      else if (!size) error.value = '沒有取得音訊，請再錄一次。'
      else audio.value = new Blob(chunks, { type: (current.mimeType || mimeType).split(';')[0] })
    }
    current.start(250)
    startedAt = Date.now()
    elapsed.value = 0
    recording.value = true
    timer = setInterval(() => {
      elapsed.value = Math.min(maxSeconds, Math.floor((Date.now() - startedAt) / 1000))
      if (elapsed.value >= maxSeconds) stopRecording()
    }, 200)
  } catch (err) {
    cleanStream()
    if (alive) error.value = err instanceof DOMException && err.name === 'NotAllowedError'
      ? '麥克風權限未開啟，可以改用文字。' : '無法開始錄音，可以改用文字。'
  } finally {
    if (alive) opening.value = false
  }
}

async function save() {
  const input = audio.value || text.value.trim()
  if (!input || blocked.value) return
  if (savedKey?.input !== input) savedKey = { input, id: crypto.randomUUID() }
  saving.value = true
  error.value = ''
  try {
    const draft = typeof input === 'string'
      ? await createMemoryDraft(input, savedKey.id)
      : await uploadMemoryAudio(input, savedKey.id, props.transcribeOnly)
    if (alive) emit('saved', draft)
  } catch (err) {
    if (alive) error.value = err instanceof ApiError ? err.detail : '尚未收到伺服器確認，請留在此頁重試。'
  } finally {
    if (alive) saving.value = false
  }
}
function close() {
  if (blocked.value) return
  if (text.value.trim() || audio.value) discard.value = true
  else emit('close')
}
document.addEventListener('visibilitychange', foregroundChanged)
onBeforeUnmount(() => {
  alive = false
  stopRecording()
  cleanStream()
  document.removeEventListener('visibilitychange', foregroundChanged)
})
</script>

<template>
  <AppDialogFrame :visible="true" :label="transcribeOnly ? '語音輸入' : '快速記憶'" :busy="blocked" initial-focus=".record-action" @close="close">
    <header class="utility-heading"><h3>{{ transcribeOnly ? '語音輸入' : '快速記憶' }}</h3></header>
    <div class="capture-body">
      <template v-if="!transcribeOnly && !audio && !recording">
        <label for="quick-memory-text">今天記得什麼？</label>
        <textarea id="quick-memory-text" v-model="text" class="form-input" rows="4" maxlength="10000" placeholder="我記得今天……" :disabled="saving || opening" />
      </template>
      <p v-if="recording || audio" class="capture-time">{{ time }}</p>
      <audio v-if="playback" :src="playback" controls aria-label="試聽錄音" />
      <div v-if="!text.trim()" class="capture-controls">
        <button v-if="recording" type="button" class="btn btn-primary record-action" @click="stopRecording">停止錄音</button>
        <button v-else type="button" class="btn btn-secondary record-action" :disabled="opening || saving" @click="startRecording">
          <AppIcon name="mic" />{{ opening ? '等候麥克風權限…' : audio ? '重新錄音' : '開始錄音' }}
        </button>
        <button v-if="audio && !recording" type="button" class="btn btn-link" :disabled="saving" @click="audio = null">移除錄音</button>
      </div>
      <p v-if="!text.trim() && !audio" class="capture-help">每次最長 90 秒</p>
      <p v-if="audio || recording" class="capture-help">儲存會將音訊送交語音轉錄服務。收到伺服器確認前，關閉頁面可能遺失錄音。</p>
      <p v-if="saving" role="status">{{ audio ? '正在上傳錄音…' : '正在儲存文字…' }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
    <footer class="utility-actions">
      <button type="button" class="btn btn-secondary" :disabled="blocked" @click="close">取消</button>
      <button type="button" class="btn btn-primary" :disabled="blocked || (!text.trim() && !audio)" @click="save">儲存草稿</button>
    </footer>
  </AppDialogFrame>
  <ConfirmDialog :visible="discard" title="放棄這段記憶？" message="尚未儲存的內容會遺失。"
    cancel-text="繼續編輯" confirm-text="放棄" @cancel="discard = false" @confirm="emit('close')" />
</template>

<style scoped src="./QuickMemoryCapture.css"></style>
