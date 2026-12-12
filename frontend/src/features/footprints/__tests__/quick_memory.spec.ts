import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MemoryDrafts from '../MemoryDrafts.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import * as drafts from '@/api/memoryDraft'
import QuickMemoryCapture from '../QuickMemoryCapture.vue'
import { createMemoryDraft, uploadMemoryAudio } from '@/api/memoryDraft'

vi.mock('@/api/memoryDraft', () => ({
  listMemoryDrafts: vi.fn(), deleteMemoryDraft: vi.fn(),
  createMemoryDraft: vi.fn(),
  uploadMemoryAudio: vi.fn(),
}))

afterEach(() => {
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('QuickMemoryCapture', () => {
  it('列表取消刪除不開啟草稿，確認時使用選中版本', async () => {
    const row = { id: 'one', fields: {}, status: 'ready', version: 3, text: '夜市', created_at: '2026-12-12' } as drafts.MemoryDraft
    vi.spyOn(drafts, 'listMemoryDrafts').mockResolvedValueOnce({ items: [row] }).mockResolvedValue({ items: [] })
    const remove = vi.spyOn(drafts, 'deleteMemoryDraft').mockResolvedValue(undefined)
    const host = mount(MemoryDrafts, { props: { source: null } })
    await flushPromises()
    await host.get('.row-delete').trigger('click')
    const dialog = host.findAllComponents(ConfirmDialog).find(d => d.props('visible'))!
    dialog.vm.$emit('cancel')
    await flushPromises()
    expect(remove).not.toHaveBeenCalled()
    await host.get('.row-delete').trigger('click')
    dialog.vm.$emit('confirm')
    await flushPromises()
    expect(remove).toHaveBeenCalledWith('one', 3)
    expect(host.emitted('pick')).toBeUndefined()
    expect(host.find('.row-delete').exists()).toBe(false)
    host.unmount()
  })

  it('protects typed content from accidental dismissal and recording', async () => {
    const host = mount(QuickMemoryCapture, { props: { textOnly: true }, attachTo: document.body })
    await host.get('textarea').setValue('路上遇到了老朋友')
    expect(host.find('.record-action').exists()).toBe(false)
    await host.get('.utility-actions .btn-secondary').trigger('click')
    expect(host.emitted('close')).toBeUndefined()
    await host.get('.cancel-action').trigger('click')
    expect(host.get('textarea').element.value).toBe('路上遇到了老朋友')
    await host.get('textarea').setValue('')
    expect(host.find('.record-action').exists()).toBe(true)
    host.unmount()
  })

  it('keeps a text draft after an uncertain response and retries without allocating a new request', async () => {
    vi.mocked(createMemoryDraft).mockRejectedValueOnce(new TypeError('interrupted')).mockResolvedValueOnce({
      id: 'draft-1', version: 1, status: 'editing', original_text: '遇到有趣的人', text: '遇到有趣的人',
      fields: { place_name: null, city: '', address: '', category: '其他', date: null, time: null, timezone: 'Asia/Taipei', notes: '' },
      suggested: null, created_at: '2026-12-12T10:00:00Z', updated_at: '2026-12-12T10:00:00Z',
    })
    const host = mount(QuickMemoryCapture, { props: { textOnly: true }, attachTo: document.body })
    const text = document.body.querySelector<HTMLTextAreaElement>('#quick-memory-text')!
    const save = [...document.body.querySelectorAll<HTMLButtonElement>('button')].find(button => button.textContent?.trim() === '儲存草稿')!
    text.value = '遇到有趣的人'
    text.dispatchEvent(new Event('input', { bubbles: true }))
    await host.vm.$nextTick()
    save.click()
    await flushPromises()
    expect(text.value).toBe('遇到有趣的人')
    expect(document.body.querySelector('[role=alert]')?.textContent).toContain('尚未收到伺服器確認')
    expect(host.emitted('saved')).toBeUndefined()
    await host.get('.utility-actions .btn-primary').trigger('click')
    await flushPromises()
    expect(vi.mocked(createMemoryDraft).mock.calls[0]).toEqual(vi.mocked(createMemoryDraft).mock.calls[1])
    expect(host.emitted('saved')).toHaveLength(1)
    host.unmount()
  })
})


describe('voice shortcut', () => {
  function microphone() {
    const track = Object.assign(new EventTarget(), { stop: vi.fn() })
    const getUserMedia = vi.fn(async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }))
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } })
    vi.stubGlobal('MediaRecorder', class {
      static isTypeSupported() { return true }
      state = 'inactive'
      ondataavailable!: (event: { data: Blob }) => void
      onstop!: () => void
      start() { this.state = 'recording' }
      pause() { this.state = 'paused' }
      resume() { this.state = 'recording' }
      stop() {
        this.state = 'inactive'
        this.ondataavailable({ data: new Blob(['clip']) })
        queueMicrotask(() => this.onstop())
      }
    })
    return { track, getUserMedia }
  }

  it.each([false, true])('automatically uploads once (interruption %s)', async interrupted => {
    const { track, getUserMedia } = microphone()
    const host = mount(QuickMemoryCapture, { attachTo: document.body })
    await flushPromises()
    expect(getUserMedia).toHaveBeenCalledOnce()
    expect(host.text()).toContain('停止錄音')
    if (interrupted) track.dispatchEvent(new Event('ended'))
    else await host.get('.record-action').trigger('click')
    await flushPromises()
    expect(host.emitted('uploading')).toHaveLength(1)
    expect(uploadMemoryAudio).toHaveBeenCalledOnce()
    expect(vi.mocked(uploadMemoryAudio).mock.calls[0][3]).toBe(interrupted)
    expect(track.stop).toHaveBeenCalled()
    host.unmount()
  })

  it('reuses the same clip and request after an upload error', async () => {
    microphone()
    vi.mocked(uploadMemoryAudio).mockRejectedValueOnce(new Error('offline'))
    const host = mount(QuickMemoryCapture, { attachTo: document.body })
    await flushPromises()
    await host.get('.record-action').trigger('click')
    await flushPromises()
    expect(host.emitted('failed')).toHaveLength(1)
    await host.get('.utility-actions .btn-primary').trigger('click')
    await flushPromises()
    expect(uploadMemoryAudio).toHaveBeenCalledTimes(2)
    expect(vi.mocked(uploadMemoryAudio).mock.calls[0]).toEqual(vi.mocked(uploadMemoryAudio).mock.calls[1])
    host.unmount()
  })

  it('can resume or discard voice when switching to text without uploading', async () => {
    microphone()
    const host = mount(QuickMemoryCapture, { attachTo: document.body })
    await flushPromises()
    await host.get('.utility-actions .btn-link').trigger('click')
    await host.get('.cancel-action').trigger('click')
    await host.get('.utility-actions .btn-link').trigger('click')
    await host.get('.confirmation-backdrop .btn-danger').trigger('click')
    await flushPromises()
    expect(host.find('#quick-memory-text').exists()).toBe(true)
    expect(uploadMemoryAudio).not.toHaveBeenCalled()
    host.unmount()
  })

  it('discards a cancelled recording', async () => {
    microphone()
    const host = mount(QuickMemoryCapture, { attachTo: document.body })
    await flushPromises()
    await host.get('.utility-actions .btn-secondary').trigger('click')
    await flushPromises()
    expect(uploadMemoryAudio).not.toHaveBeenCalled()
    expect(host.emitted('close')).toHaveLength(1)
    host.unmount()
  })
})
