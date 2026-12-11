<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import AppDialogFrame from '@/components/ui/AppDialogFrame.vue'
import { request, ApiError } from '@/api/auth'
type Member = { email: string; source: 'configured' | 'invited'; invited_at: number | null }
const emit = defineEmits<{ close: [] }>()
const items = ref<Member[]>([])
const email = ref('')
const busy = ref(false)
const error = ref('')
const notice = ref('')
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
onMounted(load)
onBeforeUnmount(() => { active = false })
</script>
<template>
  <AppDialogFrame :visible="true" label="管理員後台" :busy="busy" initial-focus=".admin-close" @close="emit('close')">
    <header class="dialog-header">
      <h3>管理員後台</h3>
      <button type="button" class="btn btn-secondary admin-close" :disabled="busy" @click="emit('close')">返回 TravelMemo</button>
    </header>
    <div class="admin-content">
      <h4>邀請名單</h4>
      <p>僅允許名單中的信箱驗證登入。新增資格不會建立帳號或自動寄信，也不需重啟服務。</p>
      <form class="admin-form" @submit.prevent="invite">
        <label for="admin-email">新增 Email</label>
        <input id="admin-email" v-model="email" class="form-input" type="email" required maxlength="254" autocomplete="off" :disabled="busy" />
        <button class="btn btn-primary" type="submit" :disabled="busy || !email.trim()">新增登入資格</button>
      </form>
      <p v-if="notice" role="status">{{ notice }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <button type="button" class="btn btn-secondary" :disabled="busy" @click="load">重新載入名單</button>
      <p v-if="busy" role="status">處理中…</p>
      <p v-else>共 {{ items.length }} 個允許信箱</p>
      <ul class="member-list">
        <li v-for="member in items" :key="member.email"><span>{{ member.email }}</span><small>{{ member.source === 'configured' ? '既有設定' : '管理員邀請' }}</small></li>
      </ul>
    </div>
  </AppDialogFrame>
</template>
<style scoped>
.admin-content { display: grid; gap: .8rem; padding: 1rem; overflow-y: auto; }
.admin-form { display: grid; gap: .5rem; }
.member-list { margin: 0; padding: 0; list-style: none; }
.member-list li { display: flex; align-items: center; justify-content: space-between; gap: .5rem; overflow-wrap: anywhere; padding: .65rem 0; border-top: 1px solid var(--color-border-light); }
.member-list small { flex-shrink: 0; }
</style>
