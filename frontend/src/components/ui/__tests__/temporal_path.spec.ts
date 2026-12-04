import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'

import TemporalPath from '../TemporalPath.vue'
import type { TemporalEvidence } from '@/types/temporalEvidence'

it('preserves the record order and distinguishes verified graph edges', async () => {
  const evidence: TemporalEvidence = {
    source: 'position', anchor_id: 'a', trip_id: 'test', trip_version: 1, direction: 'next', hops: 1,
    steps: [
      { event_id: 'a', place_name: '展覽館', date: '2026-05-01', position: 0, version: 1 },
      { event_id: 'b', place_name: '餐館', date: '2026-05-02', position: 1, version: 1 }
    ]
  }
  const wrapper = mount(TemporalPath, { props: { evidence } })
  expect(wrapper.get('summary').text()).toContain('手記記錄順序')
  expect(wrapper.findAll('li').map(step => step.text())).toEqual(['展覽館 2026-05-01', '餐館 2026-05-02'])

  await wrapper.setProps({ evidence: { ...evidence, source: 'NEXT' } })
  expect(wrapper.get('summary').text()).toContain('已驗證的相鄰足跡')

  await wrapper.setProps({ evidence: { ...evidence, end_steps: [evidence.steps[1],
    { event_id: 'c', place_name: '車站', date: '2026-05-02', position: 2, version: 1 }] } })
  expect(wrapper.get('summary').text()).toContain('2 站')
  expect(wrapper.findAll('li').map(step => step.text())).toEqual(
    ['展覽館 2026-05-01', '餐館 2026-05-02', '車站 2026-05-02'],
  )
})
