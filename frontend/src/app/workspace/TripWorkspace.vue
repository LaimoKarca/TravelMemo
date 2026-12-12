<script setup lang="ts">
import { ref, reactive, computed, nextTick, watch } from 'vue'
import type { User } from '@/types/auth'
import type { EventDestination, TripListItem } from '@/types/travel'
import { createRecallState, type SearchItem, type SearchEvent } from '@/types/search'
import type { ChatWorkspaceState, Citation } from '@/types/conversation'
import StatusAlert from '@/components/ui/StatusAlert.vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import AdminPanel from '@/features/auth/AdminPanel.vue'
import BrandMark from '@/components/ui/BrandMark.vue'
import TravelDivider from '@/components/ui/TravelDivider.vue'
import TripJournal from '@/features/trips/TripJournal.vue'
import RecallSearch from '@/features/recall/RecallSearch.vue'
import SourceDetailModal from '@/features/recall/SourceDetailModal.vue'
import StandaloneFootprints from '@/features/footprints/StandaloneFootprints.vue'
import ConversationView from '@/features/chat/ConversationView.vue'
import QuickMemoryCapture from '@/features/footprints/QuickMemoryCapture.vue'
import MemoryDrafts from '@/features/footprints/MemoryDrafts.vue'
import type { DraftSource } from '@/api/memoryDraft'

const props = defineProps<{
  user: User
  loggingOut?: boolean
}>()

const emit = defineEmits<{
  (e: 'logout'): void
}>()

const adminOpen = ref(false)
watch(() => props.user.is_admin, allowed => { if (!allowed) adminOpen.value = false })
const navPress = ref<{ tab: WorkspaceTab; sequence: number } | null>(null)
const recallState = reactive(createRecallState())
const chatWorkspace = reactive<ChatWorkspaceState>({ drafts: new Map(), conversations: [] })

// Workspace active tab navigation
type WorkspaceTab = 'trips' | 'footprints' | 'drafts' | 'search' | 'chat'
const activeTab = ref<WorkspaceTab>('trips')
const workspaceMain = ref<HTMLElement | null>(null)
let tripScrollTop = 0
watch(activeTab, async (tab, previous) => {
  if (previous === 'trips') tripScrollTop = workspaceMain.value?.scrollTop ?? 0
  await nextTick()
  if (activeTab.value === tab && workspaceMain.value) {
    workspaceMain.value.scrollTop = tab === 'trips' ? tripScrollTop : 0
  }
})

interface WorkspaceTabItem {
  id: WorkspaceTab
  label: string
  shortLabel: string
  tabId: string
  panelId: string
}

const TABS: WorkspaceTabItem[] = [
  { id: 'trips', label: '旅行手記', shortLabel: '手記', tabId: 'workspace-tab-trips', panelId: 'workspace-panel-trips' },
  { id: 'footprints', label: '日常足跡', shortLabel: '足跡', tabId: 'workspace-tab-footprints', panelId: 'workspace-panel-footprints' },
  { id: 'drafts', label: '記憶草稿', shortLabel: '草稿', tabId: 'workspace-tab-drafts', panelId: 'workspace-panel-drafts' },
  { id: 'search', label: '回憶搜尋', shortLabel: '搜尋', tabId: 'workspace-tab-search', panelId: 'workspace-panel-search' },
  { id: 'chat', label: 'AI 回憶助理', shortLabel: 'AI', tabId: 'workspace-tab-chat', panelId: 'workspace-panel-chat' }
]

const tabButtonRefs = ref<(HTMLButtonElement | null)[]>([])
function setTabRef(el: any, index: number) {
  tabButtonRefs.value[index] = el as HTMLButtonElement | null
}

function switchTab(tab: WorkspaceTab) {
  draftSource.value = null
  if (tab !== 'footprints') focusedStandaloneId.value = null
  if (tab === 'trips' && activeTab.value === 'trips') {
    backToTripList()
    return
  }
  if (activeTab.value !== tab) {
    activeTab.value = tab
    clearAlert()
  }
}

const draftEditor = ref<InstanceType<typeof MemoryDrafts> | null>(null)
async function activateTab(tab: WorkspaceTab) {
  if (draftEditor.value && !await draftEditor.value.prepareLeave()) return false
  navPress.value = { tab, sequence: (navPress.value?.sequence ?? 0) + 1 }
  switchTab(tab)
  return true
}

async function handleTabKeydown(e: KeyboardEvent, currentIndex: number) {
  let targetIndex = -1
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
    targetIndex = (currentIndex + 1) % TABS.length
  } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
    targetIndex = (currentIndex - 1 + TABS.length) % TABS.length
  } else if (e.key === 'Home') {
    targetIndex = 0
  } else if (e.key === 'End') {
    targetIndex = TABS.length - 1
  }

  if (targetIndex !== -1) {
    e.preventDefault()
    if (!await activateTab(TABS[targetIndex].id)) return
    await nextTick()
    tabButtonRefs.value[targetIndex]?.focus()
  }
}

// Source detail modal & timeline jump highlight
const showSourceModal = ref(false)
const sourceModalEventId = ref<string | null>(null)
const sourceModalInitialEvent = ref<SearchEvent | null>(null)
const focusedStandaloneId = ref<string | null>(null)

function handleViewEvent(event: SearchEvent) {
  sourceModalInitialEvent.value = event
  sourceModalEventId.value = event.id
  showSourceModal.value = true
}

function handleViewSearchSource(item: SearchItem) {
  handleViewEvent(item.event)
}

function handleViewCitation(cite: Citation) {
  sourceModalInitialEvent.value = null
  sourceModalEventId.value = cite.event_id
  showSourceModal.value = true
}

const trips = ref<TripListItem[]>([])
const journal = ref<InstanceType<typeof TripJournal> | null>(null)
const textCapture = ref(false)
const uploading = ref(false)
const listVersion = ref(0)
const draftSource = ref<DraftSource | null>(null)
const captureOpen = ref(false)
const quickRecordAvailable = computed(() => !showSourceModal.value && !adminOpen.value && !captureOpen.value
  && (activeTab.value === 'trips' ? journal.value?.canQuickRecord : activeTab.value === 'footprints'
    || (activeTab.value === 'drafts' && !draftSource.value && draftEditor.value?.canRecord)))
const accountName = computed(() => props.user.email.split('@')[0])

function openDrafts(source: DraftSource | null = null) {
  switchTab('drafts')
  focusedStandaloneId.value = null
  draftSource.value = source
  if (workspaceMain.value) workspaceMain.value.scrollTop = 0
}
function startUpload() {
  uploading.value = true
  openDrafts()
}
function closeCapture() {
  captureOpen.value = textCapture.value = uploading.value = false
}
function savedCapture() {
  closeCapture()
  listVersion.value++
}
async function openTripDraft(tripId: string, draftId: string) {
  switchTab('trips')
  await nextTick()
  await journal.value?.openTripDraft(tripId, draftId)
}

async function returnHome() {
  if (draftEditor.value && !await draftEditor.value.prepareLeave()) return
  draftSource.value = null
  backToTripList()
}
function backToTripList() {
  tripScrollTop = 0
  activeTab.value = 'trips'
  showSourceModal.value = false
  journal.value?.backToTripList()
  if (workspaceMain.value) workspaceMain.value.scrollTop = 0
}

async function handleJumpToTrip(payload: EventDestination) {
  draftSource.value = null
  if (!payload.tripId) {
    if (!payload.eventId) return
    switchTab('footprints')
    focusedStandaloneId.value = payload.eventId
    return
  }
  focusedStandaloneId.value = null
  tripScrollTop = 0
  activeTab.value = 'trips'
  await nextTick()
  if (activeTab.value === 'trips') await journal.value?.openTrip(payload.tripId, payload.eventId)
}

// Alert notification state
const alertMessage = ref('')
const alertType = ref<'error' | 'success' | 'info'>('info')
const alertSequence = ref(0)

function showAlert(message: string, type: 'error' | 'success' | 'info' = 'info') {
  alertMessage.value = message
  alertType.value = type
  alertSequence.value++
}

function clearAlert() {
  alertMessage.value = ''
}

</script>

<template>
  <div class="workspace-viewport">
    <!-- Desktop Left Navigation Sidebar (~208px) -->
    <aside class="workspace-sidebar" aria-label="工作區選單">
      <!-- App Brand Title -->
      <button type="button" class="sidebar-brand brand-home" aria-label="返回旅行手記" @click="returnHome">
        <BrandMark />
        <div class="brand-text-group">
          <span class="brand-title">TravelMemo</span>
          <span class="brand-subtitle">旅程手記</span>
        </div>
      </button>

      <!-- Navigation Tabs (Desktop) -->
      <nav class="sidebar-nav" role="tablist" aria-label="工作區功能切換">
        <button
          v-for="(t, index) in TABS"
          :id="t.tabId"
          :key="t.id"
          :ref="(el) => setTabRef(el, index)"
          type="button"
          class="nav-tab-btn"
          :class="{ 'is-active': activeTab === t.id }"
          :aria-selected="activeTab === t.id"
          :aria-controls="t.panelId"
          role="tab"
          :tabindex="activeTab === t.id ? 0 : -1"
          @click="activateTab(t.id)"
          @keydown="handleTabKeydown($event, index)"
        >
          <svg v-if="t.id === 'trips'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
            <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
          </svg>
          <AppIcon v-else-if="t.id === 'footprints'" name="pin" />
          <svg v-else-if="t.id === 'drafts'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true">
            <path d="M5 3h14v12l-6 6H5zM13 21v-6h6M8 8h8M8 12h5" />
          </svg>
          <svg v-else-if="t.id === 'search'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          <svg v-else-if="t.id === 'chat'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
          </svg>
          <span>{{ t.label }}</span>
          <span v-if="navPress?.tab === t.id" :key="navPress.sequence" class="nav-wave" aria-hidden="true"></span>
        </button>
      </nav>

      <!-- Sidebar User Profile & Logout -->
      <div class="sidebar-user-section">
        <div class="user-info-card">
          <div class="user-avatar" aria-hidden="true">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
              <circle cx="12" cy="7" r="4" />
            </svg>
          </div>
          <span class="user-email">{{ accountName }}</span>
        </div>

        <div class="account-actions">
          <button v-if="user.is_admin === true" type="button" class="btn btn-secondary admin-button" aria-label="管理員後台" title="管理員後台" :disabled="loggingOut || journal?.actionInProgress" @click="adminOpen = true">管理</button>
        <button
          type="button"
          class="btn btn-secondary logout-button"
          :disabled="loggingOut || journal?.actionInProgress"
          @click="emit('logout')"
        >
          <span v-if="loggingOut" class="spinner-small ui-spinner ui-spinner--maple" aria-hidden="true"></span>
          <span>{{ loggingOut ? '登出中...' : '登出手記' }}</span>
        </button>
        </div>
      </div>

      <!-- Softened feathered organic boundary with sparse tiny maple leaf accents -->
      <TravelDivider orientation="vertical" />
    </aside>

    <!-- Mobile Top Identity Bar -->
    <header class="mobile-topbar">
      <button type="button" class="mobile-brand brand-home" aria-label="返回旅行手記" @click="returnHome"><BrandMark /><span class="brand-title">TravelMemo</span></button>
      <div class="mobile-user-row">
        <span class="mobile-user-email">{{ accountName }}</span>
        <button v-if="user.is_admin === true" type="button" class="icon-button admin-button" aria-label="管理員後台" title="管理員後台" :disabled="loggingOut || journal?.actionInProgress" @click="adminOpen = true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 2l8 4v6c0 5-4 8-8 10-4-2-8-5-8-10V6l8-4z"/><path d="m9 12 2 2 4-4"/></svg></button>
        <button
          type="button"
          class="icon-button logout-button mobile-logout"
          :aria-label="loggingOut ? '登出中' : '登出'" title="登出"
          :disabled="loggingOut || journal?.actionInProgress"
          @click="emit('logout')"
        >
          <span v-if="loggingOut" class="spinner-small ui-spinner ui-spinner--maple" aria-hidden="true"></span><AppIcon v-else name="logout" />
        </button>
      </div>
    </header>

    <!-- Main Content Area: Fluid and Spacious -->
    <main ref="workspaceMain" class="workspace-main" :class="{ 'is-chat-tab': activeTab === 'chat' }">
      <div
        class="workspace-content-pane"
        :class="{ 'is-chat-pane': activeTab === 'chat', 'has-quick-memory': quickRecordAvailable }"
      >
        <!-- Global Alert Notification Area -->
        <StatusAlert :message="alertMessage" :type="alertType" :notice-key="alertSequence" floating @dismiss="clearAlert" />

        <TripJournal
          ref="journal"
          v-model:trips="trips"
          :active="activeTab === 'trips'"
          @notice="showAlert"
          @clear-notice="clearAlert"
          @quick-memory="captureOpen = true"
        />

        <div v-if="activeTab === 'footprints'" id="workspace-panel-footprints" role="tabpanel" aria-labelledby="workspace-tab-footprints" class="tabpanel-container workspace-panel-enter" tabindex="0">
          <StandaloneFootprints :focus-id="focusedStandaloneId" @view="handleViewEvent" @jump="handleJumpToTrip" @notice="showAlert" @unfocus="focusedStandaloneId = null" @photo-deleted="journal?.handlePhotoDeleted($event)" @quick-memory="captureOpen = true" />
        </div>
        <div v-if="activeTab === 'drafts'" id="workspace-panel-drafts" role="tabpanel" aria-labelledby="workspace-tab-drafts" class="tabpanel-container workspace-panel-enter" tabindex="0">
          <MemoryDrafts ref="draftEditor" :refresh="listVersion" :uploading="uploading" :source="draftSource" @record="captureOpen = true" @create="textCapture = captureOpen = true" @pick="draftSource = $event" @saved="handleJumpToTrip" @open-trip-draft="openTripDraft" />
        </div>

        <!-- Recall Search View -->
        <div
          v-else-if="activeTab === 'search'"
          id="workspace-panel-search"
          role="tabpanel"
          aria-labelledby="workspace-tab-search"
          class="tabpanel-container workspace-panel-enter"
          tabindex="0"
        >
          <RecallSearch
            :trips="trips"
            :state="recallState"
            @view-source="handleViewSearchSource"
            @view-draft="openDrafts"
            @jump-trip="handleJumpToTrip"
          />
        </div>

        <!-- TAB 3: AI Conversation View -->
        <div
          v-else-if="activeTab === 'chat'"
          id="workspace-panel-chat"
          role="tabpanel"
          aria-labelledby="workspace-tab-chat"
          class="tabpanel-container workspace-panel-enter chat-tabpanel"
          tabindex="0"
        >
          <ConversationView
            :account-id="String(user.id)"
            :workspace="chatWorkspace"
            @open-trip="id => handleJumpToTrip({ tripId: id })"
            @view-citation="handleViewCitation"
            @view-draft="openDrafts"
            @jump-trip="handleJumpToTrip"
          />
        </div>
      </div>
    </main>

    <button v-if="quickRecordAvailable" type="button" class="btn btn-primary quick-memory-mobile" @click="captureOpen = true"><AppIcon name="mic" />快速記憶</button>
    <QuickMemoryCapture v-if="captureOpen" :text-only="textCapture" @uploading="startUpload" @failed="uploading = false" @close="closeCapture" @saved="savedCapture" />

    <!-- Mobile bottom navigation -->
    <nav class="mobile-bottom-nav" aria-label="行動快捷功能">
      <TravelDivider orientation="horizontal" />
      <button
        v-for="t in TABS"
        :key="t.id"
        type="button"
        class="mobile-nav-btn"
        :aria-label="t.label"
        :class="{ 'is-active': activeTab === t.id }"
        :aria-pressed="activeTab === t.id"
        @click="activateTab(t.id)"
      >
        <svg v-if="t.id === 'trips'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
          <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
        </svg>
        <AppIcon v-else-if="t.id === 'footprints'" name="pin" />
        <svg v-else-if="t.id === 'drafts'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true">
            <path d="M5 3h14v12l-6 6H5zM13 21v-6h6M8 8h8M8 12h5" />
          </svg>
          <svg v-else-if="t.id === 'search'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="11" cy="11" r="8" />
          <line x1="21" y1="21" x2="16.65" y2="16.65" />
        </svg>
        <svg v-else-if="t.id === 'chat'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
        </svg>
        <span>{{ t.shortLabel }}</span>
        <span v-if="navPress?.tab === t.id" :key="navPress.sequence" class="nav-wave" aria-hidden="true"></span>
      </button>
    </nav>

    <AdminPanel v-if="adminOpen && user.is_admin === true" @close="adminOpen = false" />
    <SourceDetailModal
      :visible="showSourceModal"
      :event-id="sourceModalEventId"
      :initial-event="sourceModalInitialEvent"
      :on-footprints-page="activeTab === 'footprints'"
      @close="showSourceModal = false"
      @jump="handleJumpToTrip"
    />

  </div>
</template>

<style scoped src="./TripWorkspace.css"></style>
