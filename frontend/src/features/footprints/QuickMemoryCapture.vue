<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import AppDialogFrame from '@/components/ui/AppDialogFrame.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import { ApiError } from '@/api/auth'
import { createMemoryDraft, uploadMemoryAudio, type MemoryDraft } from '@/api/memoryDraft'

const props = defineProps<{ transcribeOnly?: boolean; textOnly?: boolean }>()
const emit = defineEmits<{ close: []; uploading: []; failed: []; saved: [draft: MemoryDraft] }>()
const discard = ref(false)
function askToType() {
  if (!recording.value) return switchToText()
  if (recorder?.state === 'recording' && typeof recorder.pause === 'function') recorder.pause()
  discard.value = true
}
function continueCapture() {
  discard.value = false
  if (recording.value && recorder?.state === 'paused') recorder.resume()
}
function switchToText() {
  cancelled = true
  stopRecording()
  recorder = null
  cleanStream()
  recording.value = opening.value = discard.value = false
  typing.value = true
}

const typing = ref(Boolean(props.textOnly))
const interrupted = ref(false)
const bars = ref(Array<number>(23).fill(5))
let meter: AudioContext | undefined
let frame = 0
let cancelled = false
let stopping = false

function startMeter(input: MediaStream) {
  try {
    meter = new AudioContext()
    const analyser = meter.createAnalyser()
    analyser.fftSize = 512
    meter.createMediaStreamSource(input).connect(analyser)
    const samples = new Uint8Array(analyser.fftSize)
    let last = 0
    const update = (now: number) => {
      if (now - last > 60) {
        analyser.getByteTimeDomainData(samples)
        const peak = Math.max(...samples) - Math.min(...samples)
        bars.value = [...bars.value.slice(1), Math.min(62, 5 + peak * .55)]
        last = now
      }
      frame = requestAnimationFrame(update)
    }
    frame = requestAnimationFrame(update)
  } catch { /* Recording is available even without Web Audio. */ }
}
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
  cancelAnimationFrame(frame)
  void meter?.close().catch(() => {})
  meter = undefined
  clearInterval(timer)
  stream?.getTracks().forEach(track => track.stop())
  stream = null
}

function stopRecording(reason: 'stop' | 'interrupt' = 'stop') {
  if (stopping || !recorder) return
  stopping = true
  interrupted.value = reason === 'interrupt'
  if (recorder.state !== 'inactive') recorder.stop()
}

function foregroundChanged() {
  if (document.hidden && recording.value && !discard.value) stopRecording('interrupt')
}

function cancelCapture() {
  cancelled = true
  stopRecording()
  cleanStream()
  emit('close')
}

async function startRecording() {
  if (blocked.value || text.value.trim()) return
  error.value = ''
  cancelled = false
  typing.value = false
  interrupted.value = false
  stopping = false
  const mimeType = typeof MediaRecorder === 'undefined' ? '' : choices.find(type => MediaRecorder.isTypeSupported(type))
  if (!navigator.mediaDevices?.getUserMedia || !mimeType) {
    typing.value = true
    error.value = '這個瀏覽器無法錄音，可以直接輸入文字。'
    return
  }
  opening.value = true
  try {
    const acquired = await navigator.mediaDevices.getUserMedia({ audio: true })
    if (!alive || cancelled || document.hidden) {
      typing.value = true
      acquired.getTracks().forEach(track => track.stop())
      return
    }
    stream = acquired
    const current = new MediaRecorder(acquired, { mimeType })
    const chunks: Blob[] = []
    let size = 0
    recorder = current
    audio.value = null
    current.ondataavailable = ({ data }) => {
      size += data.size
      if (size <= maxBytes) chunks.push(data)
      else stopRecording()
    }
    for (const track of acquired.getAudioTracks()) {
      for (const event of ['ended', 'mute']) {
        track.addEventListener(event, () => {
          if (current === recorder) stopRecording('interrupt')
        }, { once: true })
      }
    }
    current.onerror = () => {
      if (current === recorder) stopRecording('interrupt')
    }
    current.onstop = () => {
      if (current !== recorder) return
      cleanStream()
      if (!alive || cancelled) return
      const pendingDiscard = discard.value
      discard.value = false
      if (!stopping) interrupted.value = true
      recording.value = false
      if (size > maxBytes) error.value = '錄音超過 10 MiB，請錄短一點。'
      else if (!size) error.value = '沒有取得音訊，請再錄一次。'
      else {
        audio.value = new Blob(chunks, { type: (current.mimeType || mimeType).split(';')[0] })
        if (!props.transcribeOnly && !pendingDiscard) void save()
      }
    }
    current.start(250)
    startMeter(acquired)
    startedAt = Date.now()
    elapsed.value = 0
    recording.value = true
    timer = setInterval(() => {
      if (recorder?.state === 'paused') { startedAt = Date.now() - elapsed.value * 1000; return }
      elapsed.value = Math.min(maxSeconds, Math.floor((Date.now() - startedAt) / 1000))
      if (elapsed.value >= maxSeconds) stopRecording()
    }, 200)
  } catch (err) {
    cleanStream()
    typing.value = true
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
  if (!props.transcribeOnly) emit('uploading')
  error.value = ''
  try {
    const draft = typeof input === 'string'
      ? await createMemoryDraft(input, savedKey.id)
      : await uploadMemoryAudio(input, savedKey.id, props.transcribeOnly, interrupted.value)
    if (alive) emit('saved', draft)
  } catch (err) {
    if (alive) emit('failed')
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
onMounted(() => {
  if (!props.transcribeOnly && !props.textOnly) void startRecording()
})
document.addEventListener('visibilitychange', foregroundChanged)
onBeforeUnmount(() => {
  alive = false
  stopRecording()
  cleanStream()
  document.removeEventListener('visibilitychange', foregroundChanged)
})
</script>

<template>
  <AppDialogFrame :visible="!saving || Boolean(transcribeOnly)" :label="transcribeOnly ? '語音輸入' : '快速記憶'" :busy="blocked" :initial-focus="typing ? '#quick-memory-text' : '.record-action'" @close="close">
    <header class="utility-heading"><h3>{{ transcribeOnly ? '語音輸入' : '快速記憶' }}</h3></header>
    <div class="capture-body">
      <template v-if="!transcribeOnly && typing && !audio && !recording">
        <label for="quick-memory-text">今天記得什麼？</label>
        <textarea id="quick-memory-text" v-model="text" class="form-input" rows="4" maxlength="10000" placeholder="我記得今天……" :disabled="saving || opening" />
      </template>
      <div v-if="recording" class="record-meter" aria-hidden="true">
        <span v-for="(height, i) in bars" :key="i" :style="{ '--level': height + 'px' }" />
      </div>
      <p v-if="recording || audio" class="capture-time">{{ time }} <small>/ 01:30</small></p>
      <p v-if="recording" class="capture-prompt" role="status">{{ elapsed >= 80 ? '即將自動停止' : '正在聆聽，說說剛剛發生的事吧' }}</p>
      <audio v-if="playback" :src="playback" controls aria-label="試聽錄音" />
      <div v-if="!text.trim()" class="capture-controls">
        <button v-if="recording" type="button" class="btn btn-primary record-action" @click="stopRecording()"><span class="stop-mark" aria-hidden="true"></span>停止錄音</button>
        <button v-else-if="!audio || transcribeOnly" type="button" class="btn btn-secondary record-action" :disabled="opening || saving" @click="startRecording">
          <span v-if="opening" class="spinner-small ui-spinner" aria-hidden="true"></span><AppIcon v-else name="mic" />{{ opening ? '等候麥克風權限…' : audio ? '重新錄音' : '開始錄音' }}
        </button>
        <button v-if="audio && !recording && transcribeOnly" type="button" class="btn btn-link" :disabled="saving" @click="audio = null">移除錄音</button>
      </div>
      <p v-if="!text.trim() && !audio && !recording" class="capture-help">每次最長 90 秒</p>
      <p v-if="audio || recording" class="capture-help">{{ transcribeOnly ? '儲存後送交語音轉錄。' : '停止或中斷後自動上傳，AI 會轉錄並整理成草稿。' }}<br>收到伺服器確認前，關閉頁面可能遺失錄音。</p>
      <p v-if="saving" role="status">{{ audio ? '正在上傳錄音…' : '正在儲存文字…' }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
    <footer class="utility-actions dialog-icon-actions">
      <button v-if="recording || opening" type="button" class="btn btn-secondary" @click="cancelCapture">取消錄音</button>
      <button v-else type="button" class="btn btn-secondary" :disabled="saving" @click="close">取消</button>
      <button v-if="!transcribeOnly && !typing && !audio && !opening" type="button" class="btn btn-link"
        @click="askToType()">改用文字</button>
      <button v-if="(typing || audio || transcribeOnly) && !recording && !opening" type="button" class="btn btn-primary" :disabled="blocked || (!text.trim() && !audio)" @click="save">{{ audio && !transcribeOnly ? '重試上傳' : '儲存草稿' }}</button>
    </footer>
  </AppDialogFrame>
  <ConfirmDialog :visible="discard" :title="recording ? '放棄錄音，改用文字？' : '放棄這段記憶？'" message="尚未儲存的內容會遺失。"
    :cancel-text="recording ? '繼續錄音' : '繼續編輯'" :confirm-text="recording ? '放棄並改用文字' : '放棄'" @cancel="continueCapture" @confirm="recording ? switchToText() : emit('close')" />
</template>

<style scoped src="./QuickMemoryCapture.css"></style>
