import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import QuickMemoryCapture from '../QuickMemoryCapture.vue'
import { createMemoryDraft } from '@/api/memoryDraft'

vi.mock('@/api/memoryDraft', () => ({
  createMemoryDraft: vi.fn(),
  uploadMemoryAudio: vi.fn(),
}))

afterEach(() => {
  document.body.innerHTML = ''
  vi.clearAllMocks()
})

describe('QuickMemoryCapture', () => {
  it('protects typed content from accidental dismissal and recording', async () => {
    const host = mount(QuickMemoryCapture, { attachTo: document.body })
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
    const host = mount(QuickMemoryCapture, { attachTo: document.body })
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
    save.click()
    await flushPromises()
    expect(vi.mocked(createMemoryDraft).mock.calls[0]).toEqual(vi.mocked(createMemoryDraft).mock.calls[1])
    expect(host.emitted('saved')).toHaveLength(1)
    host.unmount()
  })
})
