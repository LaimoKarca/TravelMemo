<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import AppDialogFrame from '@/components/ui/AppDialogFrame.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import { request, ApiError } from '@/api/auth'
type Member = { email: string; source: 'configured' | 'invited'; invited_at: number | null }
const emit = defineEmits<{ close: [] }>()
const items = ref<Member[]>([])
const email = ref('')
const emailInput = ref<HTMLInputElement | null>(null)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const pendingRemoval = ref<Member | null>(null)
const removalError = ref('')
let active = true
async function load() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await request<{ items: Member[] }>('/admin/members')
    if (active) items.value = result.items
  } catch (e) {
    if (active) error.value = e instanceof ApiError ? e.detail : '無法載入邀請名單。'
  } finally { if (active) busy.value = false }
}
async function invite() {
  if (busy.value || !email.value.trim()) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const result = await request<{ items: Member[] }>('/admin/members', {
      method: 'POST', body: JSON.stringify({ email: email.value.trim() })
    })
    if (active) {
      items.value = result.items
      email.value = ''
      notice.value = '已確認登入資格，對方可直接索取驗證碼。'
    }
  } catch (e) {
    if (active) error.value = e instanceof ApiError ? e.detail : '新增名單失敗，請稍後重試。'
  } finally { if (active) busy.value = false }
}

function confirmRemoval(member: Member) {
  if (busy.value || member.source !== 'invited') return
  removalError.value = ''
  pendingRemoval.value = member
}

async function removeInvite() {
  const member = pendingRemoval.value
  if (!member || busy.value) return
  busy.value = true
  notice.value = ''
  removalError.value = ''
  try {
    const result = await request<{ items: Member[] }>('/admin/members', {
      method: 'DELETE', body: JSON.stringify({ email: member.email })
    })
    if (!active) return
    items.value = result.items
    pendingRemoval.value = null
    notice.value = '已撤銷登入資格，該信箱的驗證碼及工作階段也已失效。'
    void nextTick(() => nextTick(() => emailInput.value?.focus()))
  } catch (e) {
    if (active) removalError.value = e instanceof ApiError ? e.detail : '撤銷登入資格失敗，請稍後重試。'
  } finally { if (active) busy.value = false }
}

onMounted(load)
onBeforeUnmount(() => { active = false })
</script>
<template>
  <AppDialogFrame :visible="true" label="管理員後台" :busy="busy || pendingRemoval !== null" initial-focus=".admin-close" @close="emit('close')">
    <header class="utility-heading">
      <h3>管理員後台</h3>
      <button type="button" class="icon-button admin-close" aria-label="返回 TravelMemo" title="返回 TravelMemo" :disabled="busy" @click="emit('close')"><AppIcon name="close" /></button>
    </header>
    <div class="admin-content">
      <h4>邀請名單</h4>
      <p>僅允許名單中的信箱驗證登入。新增資格不會建立帳號或自動寄信，也不需重啟服務。</p>
      <form class="admin-form" @submit.prevent="invite">
        <label for="admin-email">新增 Email</label>
        <input id="admin-email" ref="emailInput" v-model="email" class="form-input" type="email" required maxlength="254" autocomplete="off" :disabled="busy" />
        <button class="btn btn-primary" type="submit" :disabled="busy || !email.trim()">新增登入資格</button>
      </form>
      <p v-if="notice" role="status">{{ notice }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <button type="button" class="btn btn-secondary" :disabled="busy" @click="load">重新載入名單</button>
      <p v-if="busy" role="status">處理中…</p>
      <p v-else>共 {{ items.length }} 個允許信箱</p>
      <ul class="member-list">
        <li v-for="member in items" :key="member.email">
          <span>{{ member.email }}</span>
          <div class="member-actions">
            <small>{{ member.source === 'configured' ? '伺服器設定' : '管理員邀請' }}</small>
            <button v-if="member.source === 'invited'" type="button" class="btn btn-secondary"
              :aria-label="`撤銷 ${member.email} 的登入資格`" :disabled="busy" @click="confirmRemoval(member)">撤銷</button>
          </div>
        </li>
      </ul>
    </div>
  </AppDialogFrame>
  <ConfirmDialog
    :visible="pendingRemoval !== null"
    title="撤銷登入資格"
    :message="`撤銷 ${pendingRemoval?.email ?? ''} 的登入資格後，對方的驗證碼及工作階段會失效，原有紀錄會保留。`"
    confirm-text="撤銷資格"
    :loading="busy"
    :error-message="removalError"
    @confirm="removeInvite"
    @cancel="pendingRemoval = null"
  />
</template>
<style scoped src="./AdminPanel.css"></style>
