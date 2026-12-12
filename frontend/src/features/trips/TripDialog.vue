<script setup lang="ts">
import AppDialogFrame from '@/components/ui/AppDialogFrame.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import { ref, watch, computed } from 'vue'
import JournalNote from '@/features/trips/JournalNote.vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import PhotoPicker from '@/features/media/PhotoPicker.vue'
import { bindPhoto, listPhotos, setTripCover } from '@/api/photos'
import type { PhotoDTO } from '@/types/photo'
import type { Trip, CreateTripPayload, UpdateTripPayload } from '@/types/travel'
import TimezoneInput from '@/components/ui/TimezoneInput.vue'
import { normalizeTimezoneInput } from '@/utils/timezones'

defineOptions({ inheritAttrs: false })
const props = withDefaults(
  defineProps<{
    visible: boolean
    trip?: Trip | null
    loading?: boolean
    errorMessage?: string
    hasConflict?: boolean
    coverPhotoId?: string | null
    coverRetry?: boolean
  }>(),
  {
    trip: null,
    loading: false,
    errorMessage: '',
    hasConflict: false
  }
)

const emit = defineEmits<{
  (e: 'submit', payload: CreateTripPayload | UpdateTripPayload, coverPhotoId?: string): void
  (e: 'retry-cover'): void
  (e: 'refresh'): void
  (e: 'cancel'): void
  (e: 'cover-updated', payload: { tripId: string; photoId: string | null }): void
}>()


const name = ref('')
const startDate = ref('')
const endDate = ref('')
const timezone = ref('Asia/Taipei')
const description = ref('')
const clientValidationError = ref('')
const discardPrompt = ref(false)
const initialFields = ref('')
const coverPicker = ref<InstanceType<typeof PhotoPicker> | null>(null)
const newCover = ref<PhotoDTO[]>([])
const coverBusy = ref(false)
const coverPending = computed(() => Boolean(coverPicker.value?.isUploading || coverPicker.value?.isProcessing
  || newCover.value.some(photo => photo.status === 'pending' || photo.status === 'processing')))
const coverError = ref('')
const albumPhotos = ref<PhotoDTO[]>([])
const currentCover = ref<string | null>(props.coverPhotoId || null)
watch(() => props.coverPhotoId, id => { currentCover.value = id || null })
const coverSession = ref(0)
const isCoverSessionCurrent = (session: number) => props.visible && session === coverSession.value
watch([() => props.visible, () => props.trip?.id], ([visible]) => {
  coverSession.value++
  newCover.value = []
  coverBusy.value = false
  if (visible) {
    currentCover.value = props.coverPhotoId || null
    albumPhotos.value = []
    coverError.value = ''
  }
}, { flush: 'sync' })
async function loadAlbum(event: Event) {
  if (!(event.target as HTMLDetailsElement).open || !props.trip) return
  const session = coverSession.value
  try {
    const album = await listPhotos({ trip_id: props.trip.id })
    if (isCoverSessionCurrent(session)) albumPhotos.value = album.items
  } catch {
    if (isCoverSessionCurrent(session)) coverError.value = '暫時無法讀取相簿。'
  }
}
async function saveCover(id: string | null, needsBinding = false) {
  if (!props.visible || !props.trip || coverBusy.value) return
  const tripId = props.trip.id
  const session = coverSession.value
  coverBusy.value = true; coverError.value = ''
  try {
    if (needsBinding && id) await bindPhoto(id, 'trip', tripId)
    if (!isCoverSessionCurrent(session)) return
    await setTripCover(tripId, id)
    if (!isCoverSessionCurrent(session)) return
    currentCover.value = id
    emit('cover-updated', { tripId, photoId: id })
    if (needsBinding && id) coverPicker.value?.removePhoto(id)
  } catch {
    if (isCoverSessionCurrent(session)) coverError.value = '封面更新失敗，請稍後再試。'
  } finally {
    if (isCoverSessionCurrent(session)) coverBusy.value = false
  }
}
watch(() => newCover.value[0]?.status, status => {
  if (props.trip && status === 'ready') void saveCover(newCover.value[0].id, true)
})

const isEdit = computed(() => !!props.trip)
const dialogTitle = computed(() => (isEdit.value ? '編輯旅行手記' : '建立旅行手記'))
const tripFields = computed(() => ({
  name: name.value.trim(),
  start_date: startDate.value,
  end_date: endDate.value,
  timezone: normalizeTimezoneInput(timezone.value) || 'Asia/Taipei',
  description: description.value,
}))
const draftFields = computed(() => JSON.stringify({ ...tripFields.value,
  timezone: normalizeTimezoneInput(timezone.value) || timezone.value.trim()
}))
const hasChanges = computed(() => {
  const trip = props.trip
  if (!trip) return true
  const fields = tripFields.value
  return fields.name !== trip.name.trim() || fields.start_date !== trip.start_date || fields.end_date !== trip.end_date
    || fields.timezone !== (normalizeTimezoneInput(trip.timezone) || 'Asia/Taipei')
    || fields.description !== (trip.description || '')
})
const savingTrip = computed(() => props.loading || coverPending.value || coverBusy.value)
const saveDisabled = computed(() => savingTrip.value || !hasChanges.value || !tripFields.value.name || !startDate.value || !endDate.value)


function resetFormFromProps() {
  clientValidationError.value = ''
  if (props.trip) {
    name.value = props.trip.name
    startDate.value = props.trip.start_date
    endDate.value = props.trip.end_date
    timezone.value = props.trip.timezone || 'Asia/Taipei'
    description.value = props.trip.description || ''
  } else {
    name.value = ''
    const today = new Date().toLocaleDateString('en-CA')
    startDate.value = today
    endDate.value = new Date(new Date(today).getTime() + 86400000).toISOString().slice(0, 10)
    timezone.value = 'Asia/Taipei'
    description.value = ''
  }
  initialFields.value = draftFields.value
}

watch(() => props.visible, (visible) => {
  discardPrompt.value = false
  if (visible && !props.hasConflict) resetFormFromProps()
}, { immediate: true })

watch(
  () => props.trip,
  () => {
    resetFormFromProps()
  }
)

watch(startDate, (start) => {
  if (start && endDate.value < start) endDate.value = start
})

function handleClose() {
  if (props.loading || coverBusy.value) return
  if (!props.coverRetry && (initialFields.value !== draftFields.value || coverPicker.value?.isUploading || newCover.value.length)) {
    discardPrompt.value = true
    return
  }
  emit('cancel')
}

function discardChanges() {
  discardPrompt.value = false
  emit('cancel')
}

function handleSubmit() {
  if (savingTrip.value || props.coverRetry || !hasChanges.value) return
  clientValidationError.value = ''

  const trimmedName = tripFields.value.name
  if (!trimmedName) {
    clientValidationError.value = '請填寫旅程名稱（1 至 200 字元）。'
    return
  }
  if (trimmedName.length > 200) {
    clientValidationError.value = '旅程名稱不可超過 200 字元。'
    return
  }
  if (!startDate.value) {
    clientValidationError.value = '請選擇開始日期。'
    return
  }
  if (!endDate.value) {
    clientValidationError.value = '請選擇結束日期。'
    return
  }
  if (startDate.value > endDate.value) {
    clientValidationError.value = '結束日期不得早於開始日期。'
    return
  }
  if (description.value.length > 10000) {
    clientValidationError.value = '旅程隨筆不可超過 10,000 字元。'
    return
  }

  if (props.trip) {
    emit('submit', { ...tripFields.value, version: props.trip.version })
  } else {
    emit('submit', tripFields.value, newCover.value[0]?.id)
  }
}

</script>

<template>
  <AppDialogFrame
    v-bind="$attrs"
    :visible="visible"
    :busy="loading || coverBusy"
    class="trip-editor"
    labelled-by="trip-dialog-title"
    panel-class="editor-dialog"
    :initial-focus="isEdit ? undefined : '#trip-name-input'"
    @close="handleClose"
  >
      <header class="dialog-header">
        <h3 id="trip-dialog-title" class="dialog-title">{{ coverRetry ? '設定手記封面' : dialogTitle }}</h3>
        <button
          type="button"
          class="close-button"
          aria-label="關閉視窗"
          :disabled="loading || coverBusy"
          @click="handleClose"
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      </header>

      <!-- Conflict Notice (409) -->
      <div v-if="hasConflict" class="conflict-banner" role="alert">
        <div class="conflict-content">
          <p class="conflict-text">
            <strong>紀錄更新提示：</strong>
            此旅程資料已在其他地方更新。您剛才輸入的內容已完整保留，您可以點擊「重新載入」取得最新紀錄，或檢查後再次儲存。
          </p>
          <button
            type="button"
            class="btn btn-secondary conflict-refresh-btn"
            @click="emit('refresh')"
          >
            重新載入最新手記
          </button>
        </div>
      </div>

      <!-- General or Client Error Notice -->
      <div v-if="clientValidationError || errorMessage" class="error-banner" role="alert">
        {{ clientValidationError || errorMessage }}
      </div>

      <footer v-if="coverRetry" class="dialog-footer cover-retry-actions dialog-icon-actions">
        <button type="button" class="btn btn-secondary" :disabled="loading" @click="handleClose">先前往手記</button>
        <button type="button" class="btn btn-primary" :disabled="loading" :aria-busy="loading" @click="emit('retry-cover')">
          {{ loading ? '設定中' : '重試封面' }}
        </button>
      </footer>
      <form v-else class="dialog-form" @submit.prevent="handleSubmit">
        <div class="dialog-form-body">
        <div class="form-group">
          <label for="trip-name-input" class="form-label">
            旅程名稱 <span class="required-star">*</span>
          </label>
          <input
            id="trip-name-input"
            v-model="name"
            type="text"
            class="form-input"
            placeholder="例如：2026 冬季京都漫步"
            maxlength="200"
            required
            :disabled="loading"
          />
        </div>

        <div class="form-row">
          <div class="form-group flex-1">
            <label for="trip-start-date" class="form-label">
              開始日期 <span class="required-star">*</span>
            </label>
            <input
              id="trip-start-date"
              v-model="startDate"
              type="date"
              class="form-input"
              required
              :disabled="loading"
            />
          </div>

          <div class="form-group flex-1">
            <label for="trip-end-date" class="form-label">
              結束日期 <span class="required-star">*</span>
            </label>
            <input
              id="trip-end-date"
              v-model="endDate"
              type="date"
              class="form-input"
              :min="startDate"
              required
              :disabled="loading"
            />
          </div>
        </div>

        <div class="form-group">
          <label for="trip-timezone" class="form-label">
            時區
          </label>
          <TimezoneInput id="trip-timezone" v-model="timezone" :reference-date="startDate" :disabled="loading" />
        </div>

        <JournalNote id="trip-description" v-model="description" kind="trip" label="旅行隨筆／備忘回憶" placeholder="記下旅程的初衷、夥伴或沿途感受…" :disabled="loading" />

        <section class="cover-editor" aria-label="手記封面">
          <div class="cover-editor-heading"><h4>手記封面</h4><button v-if="isEdit && currentCover" type="button" class="btn-link" :disabled="loading || coverBusy || coverPending" @click="saveCover(null)">移除</button></div>
          <img v-if="isEdit && currentCover" :src="`/api/v1/photos/${currentCover}/thumbnail`" class="cover-preview" alt="目前手記封面" />
          <PhotoPicker :key="coverSession" ref="coverPicker" v-model:photos="newCover" :compact="true" :multiple="false" :max-photos="1" :disabled="loading || coverBusy" button-text="上傳封面" />
          <details v-if="isEdit" @toggle="loadAlbum"><summary>從旅程相簿選擇</summary><div class="cover-options"><button v-for="photo in albumPhotos" :key="photo.id" type="button" :disabled="loading || coverBusy || coverPending" :aria-label="`選為封面：${photo.caption || '相簿照片'}`" :aria-pressed="currentCover === photo.id" @click="saveCover(photo.id)"><img :src="photo.thumbnail_url" :alt="photo.caption || '相簿照片'" loading="lazy" /></button></div></details>
          <p v-if="coverError" role="alert" class="cover-error">
            {{ coverError }}
            <button v-if="isEdit && newCover[0]?.status === 'ready'" type="button" class="btn-link" :disabled="loading || coverBusy" @click="saveCover(newCover[0].id, true)">重試設定封面</button>
          </p>
        </section>
        </div>
        <footer class="dialog-footer dialog-icon-actions">
          <button
            type="button"
            class="btn btn-secondary"
            :disabled="loading || coverBusy"
            aria-label="返回" title="返回"
            @click="handleClose"
          >
            <AppIcon name="back" />
          </button>
          <button
            type="submit"
            class="btn btn-primary editor-save"
            :class="{ 'is-photo-pending': coverPending || coverBusy }"
            :disabled="saveDisabled"
            :aria-label="coverPending || coverBusy ? '等待照片處理' : loading ? '儲存中' : isEdit ? '儲存修改' : '建立旅程'"
            :title="isEdit ? '儲存修改' : '建立旅程'"
            :aria-busy="savingTrip"
          >
            <span v-if="savingTrip" class="spinner-small ui-spinner ui-spinner--on-primary" aria-hidden="true"></span>
            <AppIcon v-else name="save" />
          </button>
        </footer>
      </form>
  </AppDialogFrame>
  <ConfirmDialog :visible="visible && discardPrompt" title="放棄手記修改？"
    message="尚未儲存的內容和待加入的照片會清除。" cancel-text="繼續編輯" confirm-text="放棄修改"
    @cancel="discardPrompt = false" @confirm="discardChanges" />
</template>

<style scoped src="./TripDialog.css"></style>
