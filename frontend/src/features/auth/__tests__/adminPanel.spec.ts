import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { ApiError, request } from '@/api/auth'
import AdminPanel from '../AdminPanel.vue'

vi.mock('@/api/auth', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/api/auth')>(),
  request: vi.fn(),
}))

describe('AdminPanel', () => {
  it('keeps configured members read-only and requires confirmation before revoking', async () => {
    const configured = { email: 'owner@example.com', source: 'configured', invited_at: null }
    const invited = { email: 'member@example.com', source: 'invited', invited_at: 1000 }
    vi.mocked(request).mockResolvedValueOnce({ items: [configured, invited] })
      .mockRejectedValueOnce(new ApiError(503, '服務暫時無法使用'))
      .mockResolvedValueOnce({ items: [configured] })
    const wrapper = mount(AdminPanel, { attachTo: document.body })
    try {
      await flushPromises()
      const revoke = '[aria-label="撤銷 member@example.com 的登入資格"]'
      expect(wrapper.find('[aria-label="撤銷 owner@example.com 的登入資格"]').exists()).toBe(false)
      await wrapper.get(revoke).trigger('click')
      await wrapper.get('.cancel-action').trigger('click')
      expect(request).toHaveBeenCalledTimes(1)

      await wrapper.get(revoke).trigger('click')
      const confirm = () => wrapper.get('[aria-label="撤銷登入資格"] .btn-danger')
      await confirm().trigger('click')
      await flushPromises()
      expect(wrapper.get('[aria-label="撤銷登入資格"] [role="alert"]').text()).toBe('服務暫時無法使用')
      expect(wrapper.find(revoke).exists()).toBe(true)
      await confirm().trigger('click')
      await flushPromises()

      expect(request).toHaveBeenLastCalledWith('/admin/members', {
        method: 'DELETE', body: JSON.stringify({ email: invited.email }),
      })
      expect(wrapper.find(revoke).exists()).toBe(false)
      expect(wrapper.text()).toContain('已撤銷登入資格')
      expect(document.activeElement).toBe(wrapper.get('#admin-email').element)
    } finally {
      wrapper.unmount()
    }
  })
})
