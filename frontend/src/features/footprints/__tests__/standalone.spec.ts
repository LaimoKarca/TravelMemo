import { afterEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import EventDialog from '@/features/footprints/EventDialog.vue'
import PhotoPicker from '@/features/media/PhotoPicker.vue'
import SourceDetailModal from '@/features/recall/SourceDetailModal.vue'
import * as search from '@/api/search'
import * as photos from '@/api/photos'
import * as travel from '@/api/travel'
import StandaloneFootprints from '@/features/footprints/StandaloneFootprints.vue'
import type { Event } from '@/types/travel'
import type { PhotoDTO } from '@/types/photo'

const footprint: Event = {
  id: 'sunset', trip_id: null, position: null, place_id: 'coast', place_name: '海邊堤防',
  city: '', address: '', category: '未分類', date: '2026-11-21', time: null,
  timezone: 'Asia/Taipei', record_scope: 'standalone', notes: '臨時去看夕陽', version: 1,
}

enableAutoUnmount(afterEach)
afterEach(() => vi.restoreAllMocks())

describe('日常足跡', () => {
  it('從選單分享前先取得最新足跡', async () => {
    vi.spyOn(travel, 'listStandaloneEvents').mockResolvedValue({ items: [footprint], next_offset: null })
    vi.spyOn(travel, 'getEvent').mockResolvedValue({ ...footprint, version: 2, notes: '新心得' })
    vi.spyOn(photos, 'listPhotos').mockResolvedValue({ items: [] })
    const host = mount(StandaloneFootprints)
    await flushPromises()
    await host.get('.daily-menu-trigger').trigger('click')
    await host.findAll('.daily-menu button').find(b => b.text() === '分享足跡')!.trigger('click')
    await flushPromises()
    expect(host.emitted('view')).toBeUndefined()
    expect((document.querySelector('.share-content textarea') as HTMLTextAreaElement).value).toBe('新心得')
  })

  it('點卡片與地名都能開啟同一筆足跡，地圖和選單保持獨立', async () => {
    const entry = { ...footprint, city: '高雄', time: '16:10', map_url: 'https://maps.app.goo.gl/example' }
    vi.spyOn(travel, 'listStandaloneEvents').mockResolvedValue({ items: [entry], next_offset: null })
    const wrapper = mount(StandaloneFootprints)
    await flushPromises()
    for (const target of ['.daily-entry', '.daily-notes', '.daily-time', '.daily-city', '.daily-name']) {
      await wrapper.get(target).trigger('click')
    }
    await wrapper.get('.daily-entry a').trigger('click')
    await wrapper.get('.daily-menu-trigger').trigger('click')
    expect(wrapper.emitted('view')).toEqual(Array.from({ length: 5 }, () => [entry]))
    expect(wrapper.find('.daily-menu').exists()).toBe(true)
  })

  it('重試加入照片時沿用已建立的足跡與照片', async () => {
    vi.spyOn(travel, 'listStandaloneEvents').mockResolvedValue({ items: [], next_offset: null })
    const create = vi.spyOn(travel, 'createStandaloneEvent').mockResolvedValue(footprint)
    const photo = { id: 'staged', status: 'ready' } as PhotoDTO
    const bind = vi.spyOn(photos, 'bindPhoto').mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(photo)
    const wrapper = mount(StandaloneFootprints)
    await flushPromises()
    await wrapper.get('.quick-record').trigger('click')
    const dialog = wrapper.getComponent(EventDialog)
    await dialog.get('#event-place-name').setValue(footprint.place_name)
    dialog.getComponent(PhotoPicker).vm.$emit('update:photos', [photo])
    await dialog.get('form').trigger('submit')
    await flushPromises()
    expect(dialog.get('[role="alert"]').text()).toContain('足跡已儲存')
    expect(dialog.find('form').exists()).toBe(false)
    await dialog.get('.dialog-footer .btn-primary').trigger('click')
    await flushPromises()
    expect(create).toHaveBeenCalledTimes(1)
    expect(bind.mock.calls).toEqual([[photo.id, 'event', footprint.id], [photo.id, 'event', footprint.id]])
    expect(wrapper.emitted('jump')).toEqual([[{ tripId: null, eventId: footprint.id }]])
  })
  it('搜尋列只有在有條件時才顯示清除，並可還原未篩選的清單', async () => {
    const list = vi.spyOn(travel, 'listStandaloneEvents').mockResolvedValue({ items: [footprint], next_offset: null })
    const wrapper = mount(StandaloneFootprints, { attachTo: document.body })
    await flushPromises()
    const clear = '[aria-label="清除搜尋與篩選"]'
    expect(wrapper.find(clear).exists()).toBe(false)

    const filters = wrapper.get('[aria-controls="daily-filters"]')
    await filters.trigger('click')
    await wrapper.get<HTMLInputElement>('input[type="search"]').setValue('夕陽')
    await wrapper.get('#daily-filters input').setValue('臺中')
    await wrapper.get('form[role="search"]').trigger('submit')
    await flushPromises()
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ q: '夕陽', city: '臺中' }))

    await wrapper.get(clear).trigger('click')
    await flushPromises()
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({
      q: '', city: '', category: '', date_from: '', date_to: '', offset: 0,
    }))
    expect(wrapper.find(clear).exists()).toBe(false)
    expect(document.activeElement).toBe(filters.element)
  })

  it('只開啟一個操作選單，點空白處或按 Escape 可收合', async () => {
    vi.spyOn(travel, 'listStandaloneEvents').mockResolvedValue({
      items: [footprint, { ...footprint, id: 'second', place_name: '海邊步道' }], next_offset: null,
    })
    const wrapper = mount(StandaloneFootprints, { attachTo: document.body })
    await flushPromises()
    const [first, second] = wrapper.findAll<HTMLButtonElement>('.daily-menu-trigger')
    await first.trigger('click')
    expect(first.attributes('aria-expanded')).toBe('true')
    await second.trigger('click')
    expect(first.attributes('aria-expanded')).toBe('false')
    expect(second.attributes('aria-expanded')).toBe('true')
    await wrapper.get('.daily-header').trigger('pointerdown')
    expect(second.attributes('aria-expanded')).toBe('false')
    await first.trigger('click')
    await wrapper.get('.daily-menu button').trigger('keydown', { key: 'Escape' })
    expect(first.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(first.element)
  })

  it('只填地點即可記錄，保留未知抵達時間', async () => {
    const wrapper = mount(EventDialog, { props: { visible: true } })
    expect(wrapper.find('#event-timezone').exists()).toBe(false)
    await wrapper.get('#event-place-name').setValue('海邊堤防')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')?.[0]?.[0]).toMatchObject({
      place_name: '海邊堤防', category: '未分類', date: expect.stringMatching(/^\d{4}-\d\d-\d\d$/),
      timezone: 'Asia/Taipei', time: null,
    })
    wrapper.unmount()
  })

  it('編輯日常足跡時保留已儲存的時區', async () => {
    vi.spyOn(photos, 'listPhotos').mockResolvedValue({ items: [] })
    const wrapper = mount(EventDialog, { props: { visible: true, event: { ...footprint, timezone: 'Asia/Tokyo' } } })
    const save = wrapper.get('button[type="submit"]')
    expect(save.attributes('disabled')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
    await wrapper.get('#event-time').setValue('01:20')
    expect(save.attributes('disabled')).toBeUndefined()
    await wrapper.get('#event-time').setValue('')
    expect(save.attributes('disabled')).toBeDefined()
    await wrapper.get('#event-time').setValue('01:20')
    await wrapper.get('form').trigger('submit')
    const payload = wrapper.emitted('submit')?.[0]?.[0]
    expect(payload).toMatchObject({ date: footprint.date, time: '01:20' })
    expect(payload).not.toHaveProperty('timezone')
    wrapper.unmount()
  })

  it('來源詳情可跳到未歸入手記的足跡', async () => {
    vi.spyOn(photos, 'listPhotos').mockResolvedValue({ items: [] })
    vi.spyOn(search, 'getEvent').mockResolvedValue(footprint)
    const wrapper = mount(SourceDetailModal, { props: { visible: true, eventId: footprint.id } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('所屬手記')
    const button = wrapper.get('.jump-btn')
    expect(button.text()).toBe('前往足跡')
    await button.trigger('click')
    expect(wrapper.emitted('jump')).toEqual([[{ tripId: null, eventId: footprint.id }]])
  })

  it('在足跡頁隱藏重複跳轉，重新讀到手記歸屬時仍可跳轉', async () => {
    vi.spyOn(photos, 'listPhotos').mockResolvedValue({ items: [] })
    const get = vi.spyOn(search, 'getEvent').mockResolvedValue(footprint)
    const wrapper = mount(SourceDetailModal, { props: { visible: true, eventId: footprint.id, onFootprintsPage: true } })
    await flushPromises()
    expect(wrapper.find('.jump-btn').exists()).toBe(false)
    await wrapper.setProps({ visible: false })
    get.mockResolvedValue({ ...footprint, trip_id: 'trip-a' })
    await wrapper.setProps({ visible: true, initialEvent: footprint })
    await flushPromises()
    expect(wrapper.get('.jump-btn').text()).toBe('前往手記')
    await wrapper.get('.jump-btn').trigger('click')
    expect(wrapper.emitted('jump')).toEqual([[{ tripId: 'trip-a', eventId: footprint.id }]])
  })

  it('能定位不在第一頁的足跡並繼續載入', async () => {
    const list = vi.spyOn(travel, 'listStandaloneEvents')
      .mockResolvedValueOnce({ items: [], next_offset: 20 })
      .mockResolvedValueOnce({ items: [footprint], next_offset: null })
    vi.spyOn(travel, 'getEvent').mockResolvedValue(footprint)
    const wrapper = mount(StandaloneFootprints, { props: { focusId: footprint.id } })
    await flushPromises()
    expect(wrapper.get('[data-focused=true]').text()).toContain('海邊堤防')
    await wrapper.get('.load-more').trigger('click')
    await flushPromises()
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ limit: 20, offset: 20 }))
    expect(wrapper.findAll('.daily-entry')).toHaveLength(1)
  })

  it('翻頁與重試沿用已套用的篩選，無效日期保留結果', async () => {
    const list = vi.spyOn(travel, 'listStandaloneEvents')
      .mockResolvedValueOnce({ items: [], next_offset: null })
      .mockResolvedValueOnce({ items: [footprint], next_offset: 20 })
      .mockRejectedValueOnce(new Error('暫時離線'))
      .mockResolvedValueOnce({ items: [{ ...footprint, id: 'second' }], next_offset: null })
    const wrapper = mount(StandaloneFootprints)
    await flushPromises()
    await wrapper.get('[aria-controls="daily-filters"]').trigger('click')
    const [city, , from, to] = wrapper.findAll('#daily-filters input')
    const form = wrapper.get('form[role="search"]')
    await city.setValue('宜蘭')
    await form.trigger('submit')
    await flushPromises()
    await city.setValue('臺中')
    await from.setValue('2026-12-02')
    await to.setValue('2026-12-01')
    await form.trigger('submit')
    expect(list).toHaveBeenCalledTimes(2)
    expect(wrapper.get('#daily-date-error').text()).toContain('結束日期')
    await wrapper.get('.load-more').trigger('click')
    await flushPromises()
    await wrapper.get('.daily-error button').trigger('click')
    await flushPromises()
    expect(list.mock.calls.slice(2)).toEqual(Array(2).fill([
      expect.objectContaining({ city: '宜蘭', date_from: '', date_to: '', offset: 20 })
    ]))
    expect(wrapper.findAll('.daily-entry')).toHaveLength(2)
  })
})
