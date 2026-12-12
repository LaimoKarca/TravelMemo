import { describe, it, expect } from 'vitest'
import { drawNoteLine, shareText } from '../footprintShare'

it('aligns full lines without splitting numbers or stretching short lines', () => {
  const draws: [string, number][] = []
  const ctx = {
    measureText: (text: string) => ({ width: text.length * 10 }),
    fillText: (text: string, x: number) => draws.push([text, x]),
  } as unknown as CanvasRenderingContext2D
  drawNoteLine(ctx, '加10%費', 5, 0, 56)
  expect(draws).toEqual([['加', 5], ['10%', 18], ['費', 51]])
  drawNoteLine(ctx, '短句', 5, 0, 56)
  expect(draws.at(-1)).toEqual(['短句', 5])
})
describe('footprint share', () => {
  it('includes only selected fields and includes the homepage without a slogan', () => {
    const base = { place: '木作廊', date: '2026-12-12', city: '台中', address: '', notes: '手記心得', invitation: 'https://example.test/' }
    expect(shareText(base)).toBe('木作廊\n\n2026-12-12 · 台中\n\n手記心得\n\nTravelMemo\nhttps://example.test/')
    expect(shareText({ ...base, address: '測試地址', invitation: 'https://example.test/' })).toContain('測試地址')
    expect(shareText({ ...base, invitation: 'https://example.test/' })).toContain('https://example.test/')
  })
})
