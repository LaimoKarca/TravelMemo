<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ApiError } from '@/api/auth'
import { getFootprintDraft } from '@/api/footprint'
import type { FootprintDraft } from '@/types/footprint'
import * as api from '@/api/memoryDraft'
import type { DraftDestination, DraftSource, MemoryDraft, MemoryFields } from '@/api/memoryDraft'
import type { Event, EventDestination } from '@/types/travel'
import AppIcon from '@/components/ui/AppIcon.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import AttachFootprintDialog from './AttachFootprintDialog.vue'

const props = defineProps<{ source: DraftSource | null; refresh?: number; uploading?: boolean }>()
const emit = defineEmits<{
  record: []; create: []; pick: [draft: DraftSource | null]; saved: [destination: EventDestination]
  'open-trip-draft': [id: string, draftId: string]
}>()
const drafts = ref<MemoryDraft[]>([])
const nextOffset = ref<number | null>(null)
const draft = ref<MemoryDraft | null>(null)
const tripDraft = ref<FootprintDraft | null>(null)
const sourceText = ref('')
const fields = ref<MemoryFields | null>(null)
const heading = ref<HTMLElement | null>(null)
const error = ref('')
const notice = ref('')
const loading = ref(false)
const busy = ref(false)
const confirmDelete = ref<MemoryDraft | null>(null)
const discardEdits = ref(false)
const attaching = ref(false)
const recordingStatus = computed(() => draft.value?.status === 'transcribing' || draft.value?.status === 'organizing')
const changed = computed(() => draft.value && (sourceText.value !== draft.value.text || JSON.stringify(fields.value) !== JSON.stringify(draft.value.fields)))
const canCommit = computed(() => Boolean(fields.value?.place_name?.trim() && fields.value.date && fields.value.timezone))
const attachment = computed(() => ({
  place_name: fields.value?.place_name || '',
  date: fields.value?.date || '',
  timezone: fields.value?.timezone || 'Asia/Taipei',
}))
let generation = 0
let pollTimer: ReturnType<typeof setTimeout> | undefined
let commitKey: string | undefined
let commitDestination: string | undefined
let operationKey: string | undefined
let operationKind: string | undefined

const labels: Record<MemoryDraft['status'], string> = {
  editing: '待確認', ready: '待確認', failed: '處理失敗', committed: '已轉存足跡',
  transcribing: '正在轉錄語音', organizing: 'AI 正在整理',
}
function message(err: unknown) {
  return err instanceof ApiError ? err.detail : '暫時無法讀取或儲存草稿，請稍後再試。'
}
function pick(row: MemoryDraft) {
  emit('pick', { id: row.id, source: 'quick_memory', version: row.version, state: 'current' })
}
function adopt(row: MemoryDraft) {
  draft.value = row
  fields.value = { ...row.fields }
  sourceText.value = row.text
}
watch(changed, dirty => { if (dirty) notice.value = '' })
function schedulePoll(ticket: number) {
  clearTimeout(pollTimer)
  pollTimer = setTimeout(() => void load(ticket, true), 1800)
}
async function load(ticket: number, background = false) {
  if (!background) {
    error.value = ''
    loading.value = true
  }
  const source = props.source
  try {
    if (!source) {
      const result = await api.listMemoryDrafts()
      if (ticket !== generation) return
      if (background && drafts.value.length > result.items.length && result.next_offset != null) {
        const updated = new Set(result.items.map(item => item.id))
        drafts.value = [...result.items, ...drafts.value.filter(item => !updated.has(item.id))]
      } else {
        drafts.value = result.items
        nextOffset.value = result.next_offset ?? null
      }
      if (drafts.value.some(d => ['transcribing', 'organizing'].includes(d.status))) schedulePoll(ticket)
    } else if (source.source === 'trip_draft' && source.trip_id) {
      const result = await getFootprintDraft(source.trip_id, source.id)
      if (ticket === generation) tripDraft.value = result
    } else {
      const result = await api.getMemoryDraft(source.id)
      if (ticket !== generation) return
      adopt(result)
      if (recordingStatus.value) schedulePoll(ticket)
    }
  } catch (err) {
    if (ticket === generation) error.value = message(err)
  } finally {
    if (ticket === generation) loading.value = false
  }
}
async function loadMore() {
  if (nextOffset.value === null || busy.value) return
  busy.value = true
  const ticket = generation
  try {
    const result = await api.listMemoryDrafts(nextOffset.value)
    if (ticket !== generation) return
    const known = new Set(drafts.value.map(row => row.id))
    drafts.value = [...drafts.value, ...result.items.filter(row => !known.has(row.id))]
    nextOffset.value = result.next_offset ?? null
  } catch (err) { if (ticket === generation) error.value = message(err) }
  finally { busy.value = false }
}
watch([() => props.source, () => props.source ? null : props.refresh], async () => {
  clearTimeout(pollTimer)
  const ticket = ++generation
  draft.value = null
  tripDraft.value = null
  notice.value = ''
  attaching.value = false
  commitKey = undefined
  operationKey = undefined
  await nextTick()
  if (ticket === generation && props.source) heading.value?.focus()
  if (ticket === generation) await load(ticket)
}, { immediate: true })
onBeforeUnmount(() => { generation++; clearTimeout(pollTimer) })

async function persist() {
  if (!draft.value || !fields.value || !changed.value) return
  const row = draft.value
  adopt(await api.patchMemoryDraft(row.id, {
    version: row.version, text: sourceText.value, fields: fields.value,
  }))
  commitKey = undefined
  operationKey = undefined
}
async function run(action: 'save' | 'organize' | 'retry-audio') {
  if (!draft.value || busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  const ticket = generation
  try {
    if (action !== 'retry-audio') await persist()
    if (ticket !== generation || !draft.value) return
    if (action === 'save') { notice.value = '草稿已儲存。'; return }
    if (!operationKey || operationKind !== action) operationKey = crypto.randomUUID()
    operationKind = action
    const body = { version: draft.value.version, request_id: operationKey }
    const task = action === 'organize' ? api.organizeMemoryDraft : api.retryMemoryAudio
    const result = await task(draft.value.id, body)
    if (ticket !== generation) return
    adopt(result)
    operationKey = undefined
    if (recordingStatus.value) schedulePoll(ticket)
  } catch (err) { if (ticket === generation) error.value = message(err) }
  finally { busy.value = false }
}
const helpOpen = ref(true)
try { helpOpen.value = localStorage.getItem('memory-help') !== 'closed' } catch { /* Storage unavailable. */ }
function toggleHelp() {
  helpOpen.value = !helpOpen.value
  try { localStorage.setItem('memory-help', helpOpen.value ? 'open' : 'closed') } catch { /* Session only. */ }
}
async function convert(destination?: DraftDestination): Promise<Event> {
  if (!draft.value) throw new Error('找不到草稿。')
  await persist()
  const key = JSON.stringify(destination || {})
  if (!commitKey || key !== commitDestination) {
    commitKey = crypto.randomUUID()
    commitDestination = key
  }
  const result = await api.commitMemoryDraft(draft.value.id, {
    version: draft.value.version, request_id: commitKey, ...destination,
  })
  adopt(result.draft)
  return result.event
}
function eventSaved(event: Event) {
  emit('saved', { tripId: event.trip_id, eventId: event.id })
}
async function convertStandalone() {
  if (busy.value || !canCommit.value) return
  busy.value = true
  error.value = ''
  try { eventSaved(await convert()) }
  catch (err) { error.value = message(err) }
  finally { busy.value = false }
}
async function remove() {
  const target = confirmDelete.value
  if (!target || busy.value) return
  busy.value = true
  try {
    await api.deleteMemoryDraft(target.id, target.version)
    confirmDelete.value = null
    if (props.source) emit('pick', null)
    else {
      clearTimeout(pollTimer)
      error.value = ''
      drafts.value = drafts.value.filter(row => row.id !== target.id)
      if (nextOffset.value !== null) nextOffset.value = drafts.value.length
      await load(++generation, true)
    }
  } catch (err) {
    confirmDelete.value = null
    error.value = message(err)
  } finally { busy.value = false }
}
async function prepareLeave() {
  if (busy.value || attaching.value || confirmDelete.value || discardEdits.value) return false
  if (!changed.value) return true
  if (!sourceText.value.trim()) {
    error.value = '記憶內容不能留白。請補上內容或放棄修改。'
  } else {
    await run('save')
  }
  if (error.value) heading.value?.focus()
  return !error.value && !changed.value
}
defineExpose({ prepareLeave, canRecord: computed(() => !busy.value && !confirmDelete.value && !props.uploading) })
async function back() {
  if (!await prepareLeave()) return
  if (props.source) emit('pick', null)
}
function restoreDraft() {
  if (draft.value) adopt(draft.value)
  discardEdits.value = false
  error.value = ''
}
function formattedDate(value: string) {
  return new Intl.DateTimeFormat('zh-TW', { timeZone: 'Asia/Taipei', dateStyle: 'medium' }).format(new Date(value))
}
</script>

<template>
  <section class="memory-drafts" aria-labelledby="memory-drafts-title">
    <header class="memory-heading">
      <button v-if="source" type="button" class="icon-button" aria-label="返回" title="返回" :disabled="busy" @click="back"><AppIcon name="back" /></button>
      <h2 id="memory-drafts-title" ref="heading" class="workspace-page-title" tabindex="-1">記憶草稿</h2>
      <button v-if="!source" class="btn btn-secondary quick-memory-desktop" type="button" :disabled="uploading" @click="emit('record')"><AppIcon name="mic" />快速記憶</button>
      <button v-if="!source" class="btn btn-secondary new-text" type="button" :disabled="uploading" @click="emit('create')">＋ 寫一筆</button>
    </header>
    <div v-if="!source" class="memory-help">
      <button class="btn-link" type="button" :aria-expanded="helpOpen" @click="toggleHelp">怎麼說，AI 會記得更清楚？ {{ helpOpen ? '−' : '＋' }}</button>
      <template v-if="helpOpen">
        <p>像跟朋友聊天一樣，說說和誰、什麼時候、在哪裡、做了什麼、吃了什麼，還有當下的感受。</p>
        <p>「今天晚上六點半，我和阿翔去臺中逢甲夜市的阿明炭烤牛肉串，點了兩串牛肉和一份烤杏鮑菇，總共花了 180 元。牛肉很嫩，炭香很濃，雖然排了快半小時，下次還想來！」</p>
        <p>記得多少就說多少。停止錄音後，AI 會在這裡幫你整理。</p>
      </template>
    </div>
    <p v-if="uploading" role="status"><span class="spinner-small ui-spinner ui-spinner--maple" aria-hidden="true"></span> 正在上傳，收到確認前請勿關閉頁面。</p>
    <p v-else-if="refresh && !source && drafts.some(row => ['transcribing','organizing'].includes(row.status))" role="status">已收到，現在可以離開這個頁面。</p>
    <p v-if="loading" role="status">正在讀取草稿…</p>
    <p v-if="error" role="alert">{{ error }} <button v-if="!changed" type="button" class="btn-link" @click="load(generation)">重新讀取</button>
      <button v-else type="button" class="btn btn-secondary" :disabled="busy" @click="discardEdits = true">放棄修改</button>
    </p>

    <template v-if="!loading && !source">
      <p v-if="!drafts.length && !error && !uploading">目前沒有快速記憶。點「快速記憶」錄音，或選「寫一筆」輸入文字。</p>
      <ul v-else class="memory-list">
        <li v-for="row in drafts" :key="row.id">
          <button type="button" @click="pick(row)">
            <strong>{{ row.fields.place_name || row.text || '語音記憶' }}</strong>
            <span v-if="row.fields.place_name && row.text" class="memory-excerpt">{{ row.text }}</span>
            <small>{{ formattedDate(row.created_at) }} · {{ labels[row.status] }}{{ row.interrupted ? " · 錄音中斷" : "" }}</small>
          </button>
          <button v-if="!['transcribing', 'organizing'].includes(row.status)" type="button" class="row-delete"
            :disabled="busy" :aria-label="`刪除草稿：${row.fields.place_name || row.text || formattedDate(row.created_at)}`"
            @click="confirmDelete = row"><AppIcon name="trash" /></button>
        </li>
      </ul>
      <button v-if="nextOffset !== null" type="button" class="btn btn-secondary" :disabled="busy" @click="loadMore">載入更多草稿</button>
    </template>
    <article v-else-if="tripDraft && source?.trip_id" class="memory-detail">
      <p>手記的 AI 幫我記草稿 · {{ tripDraft.record_date }}</p>
      <p class="preserve-lines">{{ tripDraft.text }}</p>
      <button v-if="tripDraft.status !== 'committed'" type="button" class="btn btn-primary" @click="emit('open-trip-draft', source.trip_id, tripDraft.id)">到手記繼續編輯</button>
    </article>
    <article v-else-if="draft && fields" class="memory-detail">
      <p role="status">{{ notice || labels[draft.status] }} · {{ formattedDate(draft.created_at) }}</p>
      <p v-if="draft.interrupted">錄音中斷，請檢查內容是否完整。</p>
      <p v-if="draft.error" role="alert">{{ draft.error }}</p>
      <button v-if="draft.can_retry_audio" type="button" class="btn btn-secondary" :disabled="busy" @click="run('retry-audio')">重試轉錄</button>
      <details v-if="draft.original_text && draft.original_text !== sourceText">
        <summary>查看原始文字</summary><p class="preserve-lines">{{ draft.original_text }}</p>
      </details>
      <template v-if="!recordingStatus && draft.status !== 'committed'">
        <label for="memory-corrected">記憶內容</label>
        <textarea id="memory-corrected" v-model="sourceText" class="form-input" rows="5" maxlength="10000" :disabled="busy || attaching" />
        <div class="memory-actions">
          <button type="button" class="btn btn-primary" :disabled="busy || !changed || !sourceText.trim()" @click="run('save')">儲存草稿</button>
          <button type="button" class="btn btn-secondary" :disabled="busy || !sourceText.trim()" @click="run('organize')">{{ draft.suggested ? 'AI 重新整理' : 'AI 整理' }}</button>
        </div>
        <details class="memory-event" :open="Boolean(draft.suggested || fields.place_name)">
          <summary>足跡資料與轉存</summary>
          <p v-if="draft.suggested">AI 整理結果可能有誤，轉存前請核對內容。</p>
          <fieldset :disabled="busy || attaching">
            <label>地點<input v-model="fields.place_name" class="form-input" maxlength="200" /></label>
            <label>城市<input v-model="fields.city" class="form-input" maxlength="200" /></label>
            <label>日期<input :value="fields.date" @input="fields.date = ($event.target as HTMLInputElement).value || null" type="date" class="form-input" /></label>
            <label>抵達時間<input :value="fields.time" @input="fields.time = ($event.target as HTMLInputElement).value || null" type="time" class="form-input" /></label>
            <label>時區<input v-model="fields.timezone" class="form-input" /></label>
            <label>分類<input v-model="fields.category" class="form-input" maxlength="200" /></label>
            <label class="memory-address">地址或 Google Maps 連結<input v-model="fields.address" class="form-input" maxlength="2048" /></label>
            <label>心得<textarea v-model="fields.notes" class="form-input" rows="4" maxlength="20000" /></label>
          </fieldset>
          <p v-if="!canCommit">填寫地點與到訪日期後即可轉存。也可只保留草稿。</p>
          <div class="dialog-icon-actions memory-transfer">
            <button type="button" class="btn btn-primary" :disabled="busy || !canCommit" @click="convertStandalone">存為日常足跡</button>
            <button type="button" class="btn btn-secondary" :disabled="busy || !canCommit" @click="attaching = true">收進手記</button>
          </div>
        </details>
      </template>
      <p v-else-if="draft.status === 'committed'" class="preserve-lines">{{ sourceText }}</p>
      <button v-if="!recordingStatus" type="button" class="btn-link memory-delete" :disabled="busy" @click="confirmDelete = draft"><AppIcon name="trash" />刪除草稿</button>
    </article>

    <AttachFootprintDialog v-if="attaching" :event="attachment" :submit-attachment="convert" @close="attaching = false" @attached="eventSaved" />
    <ConfirmDialog :visible="discardEdits" title="放棄尚未儲存的修改？" message="將還原至上次儲存的草稿。"
      confirm-text="放棄修改" cancel-text="繼續編輯" @confirm="restoreDraft" @cancel="discardEdits = false" />
    <ConfirmDialog :visible="!!confirmDelete" title="刪除草稿？" :message="`將刪除「${(confirmDelete?.fields.place_name || confirmDelete?.text || '語音記憶').slice(0, 20)}」。已轉存的足跡仍會保留。`" confirm-text="刪除" :loading="busy" @confirm="remove" @cancel="confirmDelete = null" />
  </section>
</template>

<style scoped src="./MemoryDrafts.css"></style>
