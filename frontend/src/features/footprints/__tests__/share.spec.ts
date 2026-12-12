import { describe, it, expect } from 'vitest'
import { shareText } from '../footprintShare'
describe('footprint share', () => {
  it('includes only selected fields and includes the homepage without a slogan', () => {
    const base = { place: '木作廊', date: '2026-12-12', city: '台中', address: '', notes: '手記心得', invitation: 'https://example.test/' }
    expect(shareText(base)).toBe('木作廊\n\n2026-12-12 · 台中\n\n手記心得\n\nTravelMemo\nhttps://example.test/')
    expect(shareText({ ...base, address: '測試地址', invitation: 'https://example.test/' })).toContain('測試地址')
    expect(shareText({ ...base, invitation: 'https://example.test/' })).toContain('https://example.test/')
  })
})
