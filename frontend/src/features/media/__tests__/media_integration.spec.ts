import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import ConversationView from '@/features/chat/ConversationView.vue'
import RecallSearch from '@/features/recall/RecallSearch.vue'
import EventDialog from '@/features/footprints/EventDialog.vue'
import PhotoGallery from '@/features/media/PhotoGallery.vue'
import * as convApi from '@/api/conversation'
import * as searchApi from '@/api/search'
import * as photosApi from '@/api/photos'
import * as travelApi from '@/api/travel'
import type { Message } from '@/types/conversation'
import type { PhotoDTO } from '@/types/photo'
import type { TripListItem, Event } from '@/types/travel'

const mockPhoto: PhotoDTO = {
  id: 'photo-chat-1',
  caption: '嵐山渡月橋',
  version: 1,
  analysis_version: 1,
  status: 'ready',
  analysis: {
    summary: '渡月橋橫跨桂川',
    visible_text: [],
    tags: ['渡月橋', '嵐山'],
    place_candidates: ['渡月橋'],
    date_candidate: '2026-11-20',
    uncertainties: []
  },
  width: 1920,
  height: 1080,
  size_bytes: 300000,
  thumbnail_size_bytes: 20000,
  created_at: '2026-11-20T10:00:00Z',
  updated_at: '2026-11-20T10:00:00Z',
  bindings: [{ kind: 'conversation', target_id: 'conv-1' }],
  url: '/api/v1/photos/photo-chat-1/content',
  thumbnail_url: '/api/v1/photos/photo-chat-1/thumbnail'
}

const mockMessageWithPhotos: Message = {
  id: 'm-photo-reply',
  role: 'assistant',
  content: '根據您上傳的照片，這是京都嵐山的渡月橋。',
  status: 'answered',
  citations: [],
  photos: [mockPhoto],
  photo_citations: [
    {
      photo_id: 'photo-chat-1',
      version: 1,
      state: 'current',
      caption: '嵐山渡月橋',
      thumbnail_url: '/api/v1/photos/photo-chat-1/thumbnail',
      url: '/api/v1/photos/photo-chat-1/content'
    }
  ],
  answer_scope: 'image',
  created_at: '2026-11-20T10:02:00Z'
}

const mockTrips: TripListItem[] = [
  {
    id: 'trip-1',
    name: '京都秋楓紀行',
    start_date: '2026-11-20',
    end_date: '2026-11-25',
    timezone: 'Asia/Tokyo',
    description: '',
    cover_photo_id: null,
    version: 1
  }
]

describe('Media Frontend Integration', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
    vi.spyOn(convApi, 'listChatRequests').mockResolvedValue({ items: [] })
    let reply: Message | null = null
    vi.spyOn(convApi, 'enqueueMessage').mockImplementation(async (cid, rid, payload) => {
      reply = await convApi.sendMessage(cid, payload)
      return { id: rid, conversation_id: cid, status: 'completed', message: reply, error: null }
    })
    vi.spyOn(convApi, 'getChatRequest').mockImplementation(async (cid, rid) => ({ id: rid, conversation_id: cid, status: 'completed', message: reply, error: null }))

    vi.spyOn(convApi, 'listConversations').mockResolvedValue({
      items: [{ id: 'conv-1', title: '嵐山照片詢問', created_at: '2026-11-20T10:00:00Z' }]
    })
    vi.spyOn(convApi, 'listMessages').mockResolvedValue({
      items: [mockMessageWithPhotos]
    })
    vi.spyOn(travelApi, 'listTrips').mockResolvedValue({ items: mockTrips })
    vi.spyOn(travelApi, 'getTrip').mockResolvedValue({
      trip: mockTrips[0],
      events: [
        {
          id: 'evt-1',
          trip_id: 'trip-1',
          place_id: 'p-1',
          place_name: '渡月橋',
          city: '京都市',
          address: '',
          category: '景點',
          date: '2026-11-20',
          time: null,
          notes: '',
          position: 0,
          version: 1
        }
      ],
      next_edges: []
    })
    vi.spyOn(photosApi, 'bindPhoto').mockResolvedValue(mockPhoto)
    vi.spyOn(photosApi, 'listPhotos').mockResolvedValue({ items: [] })
  })

  it('renders chat message attachments, photo citations, and answer scope in ConversationView', async () => {
    const wrapper = mount(ConversationView)
    await flushPromises()

    // Select conversation
    await wrapper.find('.conversation-item').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('根據您上傳的照片，這是京都嵐山的渡月橋。')
    expect(wrapper.find('.answer-scope-pill').exists()).toBe(false)
    expect(wrapper.text()).toContain('照片來源')
    expect(wrapper.text()).toContain('嵐山渡月橋')

    // Renders photo thumbnails
    const thumbs = wrapper.findAll('.message-photo-img')
    expect(thumbs.length).toBeGreaterThan(0)
    expect(thumbs[0].attributes('src')).toBe('/api/v1/photos/photo-chat-1/thumbnail')
  })

  it('executes save-to-journal action from chat photo without duplicating file', async () => {
    const wrapper = mount(ConversationView)
    await flushPromises()

    await wrapper.find('.conversation-item').trigger('click')
    await flushPromises()

    // Click "存入手記" button
    const saveBtn = wrapper.find('.btn-save-to-journal')
    expect(saveBtn.exists()).toBe(true)
    await saveBtn.trigger('click')
    await flushPromises()

    // Modal opens
    expect(wrapper.find('.save-modal-card').exists()).toBe(true)
    expect(travelApi.listTrips).toHaveBeenCalled()

    // Select trip
    const select = wrapper.find('#save-trip-select')
    await select.setValue('trip-1')
    await flushPromises()

    // Confirm save to journal
    const confirmBtn = wrapper.findAll('.save-modal-card .btn-primary')[0]
    expect(confirmBtn.text()).toBe('')
    expect(confirmBtn.find('svg').exists()).toBe(true)
    expect(confirmBtn.attributes('aria-label')).toBe('確認加入手記')
    await confirmBtn.trigger('click')
    await flushPromises()

    expect(photosApi.bindPhoto).toHaveBeenCalledWith('photo-chat-1', 'trip', 'trip-1')
    expect(wrapper.text()).toContain('已成功將照片存入旅行手記！')
  })

  it('supports image query and displays photo search results in RecallSearch', async () => {
    vi.spyOn(searchApi, 'searchRecall').mockResolvedValue({
      items: [],
      photo_items: [
        {
          photo: mockPhoto,
          score: 0.94,
          reasons: ['圖片場景高度吻合「渡月橋」'],
          event: {
            id: 'evt-1',
            trip_id: 'trip-1',
            place_id: 'p-1',
            place_name: '渡月橋',
            city: '京都市',
            address: '',
            category: '景點',
            date: '2026-11-20',
            time: null,
            notes: '',
            position: 0,
            version: 1
          }
        }
      ],
      clarification: null,
      vector_status: 'ready'
    })

    const wrapper = mount(RecallSearch, {
      props: { trips: mockTrips }
    })
    await flushPromises()

    // Simulate staging a search photo
    const picker = wrapper.findComponent({ name: 'PhotoPicker' })
    picker.vm.$emit('update:photos', [mockPhoto])
    await flushPromises()

    // Search button is enabled even if text query is empty
    const submitBtn = wrapper.find('.search-submit-btn')
    expect(submitBtn.attributes('disabled')).toBeUndefined()

    await wrapper.find('form.search-form-card').trigger('submit')
    await flushPromises()

    expect(searchApi.searchRecall).toHaveBeenCalledWith(expect.objectContaining({
      photo_ids: ['photo-chat-1']
    }))

    // Renders photo search results section
    expect(wrapper.text()).toContain('相符照片記憶 (1)')
    expect(wrapper.get('button[aria-controls="photo-results"]').attributes('aria-expanded')).toBe('true')
    expect((wrapper.get('#photo-results').element as HTMLElement).style.display).not.toBe('none')
    await wrapper.get('button[aria-controls="photo-results"]').trigger('click')
    expect((wrapper.get('#photo-results').element as HTMLElement).style.display).toBe('none')
    expect(wrapper.text()).toContain('嵐山渡月橋')
    expect(wrapper.text()).not.toContain('圖片場景高度吻合「渡月橋」')
    await wrapper.find('form.search-form-card').trigger('submit')
    await flushPromises()
    expect((wrapper.get('#photo-results').element as HTMLElement).style.display).not.toBe('none')
  })

  it('does not send a text-only search while its selected photo is uploading', async () => {
    const search = vi.spyOn(searchApi, 'searchRecall').mockResolvedValue({ items: [], clarification: null, vector_status: 'ready' })
    let finish!: (photo: PhotoDTO) => void
    vi.spyOn(photosApi, 'uploadPhoto').mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const wrapper = mount(RecallSearch, { props: { trips: mockTrips } })
    await wrapper.get('#search-query-input').setValue('看過的橋')
    const gallery = wrapper.findAll('input[type="file"]')[1]
    Object.defineProperty(gallery.element, 'files', { value: [new File(['image'], 'bridge.jpg', { type: 'image/jpeg' })] })
    await gallery.trigger('change')

    expect(wrapper.get('.search-submit-btn').attributes('disabled')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    expect(search).not.toHaveBeenCalled()
    finish({ ...mockPhoto, status: 'ready' })
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    expect(search).toHaveBeenCalledExactlyOnceWith({ query: '看過的橋', limit: 10, photo_ids: [mockPhoto.id] })
    wrapper.unmount()
  })

  it('EventDialog stages photos on create and passes stagedPhotoIds on submit', async () => {
    const wrapper = mount(EventDialog, {
      props: {
        visible: true,
        trip: mockTrips[0],
        event: null // create mode
      }
    })
    await flushPromises()

    // Fill valid form
    await wrapper.find('#event-place-name').setValue('嵐山公園')
    await wrapper.find('#event-city').setValue('京都市')
    await wrapper.find('#event-category').setValue('景點')

    // Stage a photo
    const picker = wrapper.findComponent({ name: 'PhotoPicker' })
    picker.vm.$emit('update:photos', [mockPhoto])
    await flushPromises()

    // Submit event
    await wrapper.find('form.dialog-form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('submit')).toBeTruthy()
    const submitCall = wrapper.emitted('submit')![0]
    expect(submitCall[0]).toMatchObject({
      place_name: '嵐山公園',
      city: '京都市',
      category: '景點'
    })
    // stagedPhotoIds is passed as second argument
    expect(submitCall[1]).toEqual(['photo-chat-1'])
  })

  it('waits for photos uploaded during an edit without blocking for older pending photos', async () => {
    const [event] = (await travelApi.getTrip('trip-1')).events
    const older = { ...mockPhoto, id: 'older-photo', status: 'processing' } as PhotoDTO
    const pending = { ...older, id: 'new-photo' }
    const failed = { ...pending, status: 'failed' } as PhotoDTO
    vi.mocked(photosApi.listPhotos).mockResolvedValueOnce({ items: [older] }).mockResolvedValue({ items: [older, failed] })
    vi.mocked(photosApi.bindPhoto).mockResolvedValueOnce(pending)
    vi.spyOn(photosApi, 'uploadPhoto').mockResolvedValueOnce(pending)
    const wrapper = mount(EventDialog, { props: { visible: true, trip: mockTrips[0], event } })
    await flushPromises()
    await wrapper.get('#event-place-name').setValue('更新地點')
    const save = wrapper.get('button[type="submit"]')
    expect(save.attributes('disabled')).toBeUndefined()
    const input = wrapper.findAll('input[type="file"]')[1]
    Object.defineProperty(input.element, 'files', { value: [new File(['image'], 'new.jpg', { type: 'image/jpeg' })] })
    await input.trigger('change')
    await flushPromises()
    expect(save.attributes('aria-busy')).toBe('true')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()

    wrapper.getComponent(PhotoGallery).vm.$emit('refresh')
    await flushPromises()
    expect(save.attributes('disabled')).toBeUndefined()
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toHaveLength(1)
    wrapper.unmount()
  })

  it('ignores a previous footprint photo load and prevents deleting its photo', async () => {
    const [event] = (await travelApi.getTrip('trip-1')).events
    let finish!: (value: { items: PhotoDTO[] }) => void
    const otherPhoto = { ...mockPhoto, id: 'current-photo' }
    vi.mocked(photosApi.listPhotos)
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce({ items: [otherPhoto] })
    const remove = vi.spyOn(photosApi, 'deletePhoto')
    const wrapper = mount(EventDialog, { props: { visible: true, trip: mockTrips[0], event } })
    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true, event: { ...event, id: 'other-event' } })
    await flushPromises()
    finish({ items: [mockPhoto] })
    await flushPromises()
    const album = wrapper.getComponent(PhotoGallery)
    expect(album.props('photos')).toEqual([otherPhoto])
    album.vm.$emit('delete', { photoId: mockPhoto.id, version: mockPhoto.version })
    expect(remove).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('returns a delayed upload to its original conversation only', async () => {
    vi.mocked(convApi.listConversations).mockResolvedValueOnce({ items: [
      { id: 'a', title: '甲對話', created_at: '2026-11-20T10:00:00Z' },
      { id: 'b', title: '乙對話', created_at: '2026-11-20T09:00:00Z' }
    ] })
    let finish!: (photo: PhotoDTO) => void
    vi.spyOn(photosApi, 'uploadPhoto').mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const wrapper = mount(ConversationView)
    await flushPromises()
    const [a, b] = wrapper.findAll('.conversation-item')
    await a.trigger('click')
    await flushPromises()
    await wrapper.get('#chat-message-input').setValue('甲草稿')
    const picker = wrapper.findAll('input[type="file"]')[1]
    Object.defineProperty(picker.element, 'files', { value: [new File(['image'], 'a.jpg', { type: 'image/jpeg' })] })
    await picker.trigger('change')
    await b.trigger('click')
    await flushPromises()
    await wrapper.get('#chat-message-input').setValue('乙草稿')
    finish(mockPhoto)
    await flushPromises()
    expect(wrapper.find('.staged-preview-item').exists()).toBe(false)
    await a.trigger('click')
    await flushPromises()
    expect(wrapper.get<HTMLTextAreaElement>('#chat-message-input').element.value).toBe('甲草稿')
    expect(wrapper.findAll('.staged-preview-item')).toHaveLength(1)
    wrapper.unmount()
  })

  it('disables sending when staged photo is pending, displays reading indicator, and polls until ready', async () => {
    vi.useFakeTimers()
    const pendingPhoto: PhotoDTO = { ...mockPhoto, id: 'photo-pending-1', status: 'pending' }
    const readyPhoto: PhotoDTO = { ...mockPhoto, id: 'photo-pending-1', status: 'ready' }

    const getPhotoSpy = vi.spyOn(photosApi, 'getPhoto').mockResolvedValueOnce(readyPhoto)
    const sendMessageSpy = vi.spyOn(convApi, 'sendMessage').mockResolvedValueOnce({
      id: 'm-reply',
      role: 'assistant',
      content: '收到照片',
      status: 'answered',
      citations: [],
      created_at: '2026-11-20T10:05:00Z'
    })

    const wrapper = mount(ConversationView)
    await flushPromises()

    // Select existing conversation
    await wrapper.find('.conversation-item').trigger('click')
    await flushPromises()

    // Staging a pending photo via PhotoPicker
    const picker = wrapper.findComponent({ name: 'PhotoPicker' })
    picker.vm.$emit('update:photos', [pendingPhoto])
    await flushPromises()

    // Reading indicator should be visible
    expect(wrapper.find('.reading-indicator').exists()).toBe(true)
    expect(wrapper.text()).toContain('正在識別照片內容...')

    // Send button must be disabled
    const sendBtn = wrapper.find('.send-btn')
    expect(sendBtn.attributes('disabled')).toBeDefined()

    // Attempting to submit should be prevented
    await wrapper.find('form.chat-form').trigger('submit')
    expect(sendMessageSpy).not.toHaveBeenCalled()

    // Advance timer to trigger polling
    await vi.advanceTimersByTimeAsync(1600)
    await flushPromises()

    expect(getPhotoSpy).toHaveBeenCalledWith('photo-pending-1')
    expect(getPhotoSpy).toHaveBeenCalledTimes(1)

    // Now photo status is ready: reading indicator disappears, send button enabled
    expect(wrapper.find('.reading-indicator').exists()).toBe(false)
    expect(sendBtn.attributes('disabled')).toBeUndefined()

    // Submit now succeeds
    await wrapper.find('form.chat-form').trigger('submit')
    await flushPromises()

    expect(sendMessageSpy).toHaveBeenCalledWith('conv-1', {
      content: '',
      photo_ids: ['photo-pending-1']
    })
    vi.useRealTimers()
  })

  it('handles failed or blocked staged photos by disabling send and showing alert hint', async () => {
    const failedPhoto: PhotoDTO = { ...mockPhoto, id: 'photo-failed-1', status: 'failed' }
    const wrapper = mount(ConversationView)
    await flushPromises()

    await wrapper.find('.conversation-item').trigger('click')
    await flushPromises()

    // Stage failed photo
    const picker = wrapper.findComponent({ name: 'PhotoPicker' })
    picker.vm.$emit('update:photos', [failedPhoto])
    await flushPromises()

    // Alert hint is shown
    expect(wrapper.find('.staged-alert-hint').exists()).toBe(true)
    expect(wrapper.text()).toContain('照片未就緒，請重試或移除無法識別的照片')
    const retry = vi.spyOn(photosApi, 'retryPhoto').mockResolvedValue({ ...failedPhoto, status: 'ready' })
    await wrapper.get('.btn-staged-retry').trigger('click')
    await flushPromises()
    expect(retry).toHaveBeenCalledExactlyOnceWith(failedPhoto.id, failedPhoto.version)
    picker.vm.$emit('update:photos', [failedPhoto])
    await flushPromises()

    // Send button disabled
    const sendBtn = wrapper.find('.send-btn')
    expect(sendBtn.attributes('disabled')).toBeDefined()

    // Removing failed photo
    picker.vm.$emit('update:photos', [])
    await flushPromises()

    expect(wrapper.find('.staged-alert-hint').exists()).toBe(false)
  })
})
