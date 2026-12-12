export interface SharePayload {
  place: string
  date: string
  city: string
  address: string
  notes: string
  invitation: string
}

export function shareText(data: SharePayload): string {
  return [
    data.place,
    [data.date, data.city].filter(Boolean).join(' · '),
    data.address,
    data.notes,
    data.invitation ? '一起來使用 TravelMemo 吧！\n' + data.invitation : ''
  ].filter(Boolean).join('\n\n')
}

function wrap(ctx: CanvasRenderingContext2D, text: string, width: number): string[] {
  const segmenter = typeof Intl.Segmenter === 'function'
    ? new Intl.Segmenter('zh-TW', { granularity: 'grapheme' }) : null
  return text.split(/\r?\n/).flatMap(paragraph => {
    if (!paragraph) return ['']
    const lines: string[] = []
    let line = ''
    const chars = segmenter ? Array.from(segmenter.segment(paragraph), part => part.segment) : Array.from(paragraph)
    for (const char of chars) {
      if (line && ctx.measureText(line + char).width > width) {
        lines.push(line)
        line = char
      } else line += char
    }
    // Keep short captions balanced, including trailing emoji and punctuation.
    if (lines.length && !paragraph.includes('://') && ctx.measureText(line).width < width * .35) {
      const last = lines.length - 1
      const previous = segmenter ? Array.from(segmenter.segment(lines[last]), part => part.segment) : Array.from(lines[last])
      while (previous.length > 1 && ctx.measureText(line).width < ctx.measureText(previous.join('')).width) {
        const next = previous.at(-1)! + line
        if (ctx.measureText(next).width > width) break
        line = next
        previous.pop()
      }
      lines[last] = previous.join('')
    }
    if (line) lines.push(line)
    return lines
  })
}

export async function renderShareCard(data: SharePayload, image?: ImageBitmap): Promise<Blob> {
  if (Array.from(data.notes).length > 1000) throw new Error('notes too long')
  await document.fonts?.ready
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('canvas unavailable')
  const width = 1080, margin = 76, contentWidth = width - 2 * margin
  const font = '"Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif'
  const maple = '#A45030', ink = '#382F28', muted = '#6C5B4D'
  const blocks = [
    { text: [data.date.replaceAll('-', '.'), data.city].filter(Boolean).join('  ·  '), font: '500 36px ' + font, line: 52, color: maple, gap: 20 },
    { text: data.place, font: '700 72px ' + font, line: 96, color: ink, gap: 20 },
    { text: data.address, font: '34px ' + font, line: 52, color: muted, gap: 20 },
    { text: data.notes, font: '46px ' + font, line: 72, color: ink, gap: 36 },
    { text: data.invitation ? '一起來使用 TravelMemo 吧！\n' + data.invitation : '', font: '32px ' + font, line: 48, color: muted, gap: 24 }
  ].map(b => { ctx.font = b.font; return { ...b, lines: b.text ? wrap(ctx, b.text, contentWidth) : [] } })
  const scale = image ? Math.min(contentWidth / image.width, 1080 / image.height) : 0
  const photoHeight = image ? Math.round(image.height * scale) : 0
  const bodyHeight = blocks.reduce((n,b) => n + (b.lines.length ? b.lines.length * b.line + b.gap : 0), 0)
    + (image ? photoHeight + 40 : 0)
  const height = Math.max(640, margin + bodyHeight + 138)
  if (height > 6000) throw new Error('card too tall')
  canvas.width = width
  canvas.height = height
  ctx.fillStyle = '#FAF5EA'
  ctx.fillRect(0, 0, width, height)
  ctx.textBaseline = 'top'
  let y = (height - 138 - bodyHeight + margin) / 2
  for (const [index, block] of blocks.entries()) {
    if (block.lines.length) {
      ctx.font = block.font
      ctx.fillStyle = block.color
      for (const line of block.lines) {
        ctx.fillText(line, margin, y)
        y += block.line
      }
      y += block.gap
    }
    if (index === 2 && image) {
      const w = image.width * scale
      ctx.drawImage(image, (width - w) / 2, y + 8, w, photoHeight)
      y += photoHeight + 40
    }
  }

  // A short trail leads to the signature, outside the personal content.
  const baseline = height - 88
  ctx.fillStyle = maple
  ctx.font = '600 34px ' + font
  ctx.textAlign = 'right'
  ctx.textBaseline = 'middle'
  ctx.fillText('TravelMemo', width - margin, baseline)
  const end = width - margin - ctx.measureText('TravelMemo').width - 44
  ctx.strokeStyle = '#C2A48C'
  ctx.lineWidth = 3
  ctx.setLineDash([9, 11])
  ctx.beginPath()
  ctx.moveTo(margin, baseline)
  ctx.bezierCurveTo(290, baseline - 62, 420, baseline + 58, end, baseline)
  ctx.stroke()
  for (const x of [margin, end]) {
    ctx.beginPath()
    ctx.arc(x, baseline, 8, 0, Math.PI * 2)
    ctx.fill()
  }
  return new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('PNG unavailable')), 'image/png'))
}
