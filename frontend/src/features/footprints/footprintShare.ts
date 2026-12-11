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
  return text.split(/\r?\n/).flatMap(paragraph => {
    if (!paragraph) return ['']
    const lines: string[] = []
    let line = ''
    for (const char of Array.from(paragraph)) {
      if (line && ctx.measureText(line + char).width > width) {
        lines.push(line)
        line = char
      } else line += char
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
  const width = 1080, margin = 86, contentWidth = width - 2 * margin
  const font = '"Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif'
  const blocks = [
    { text: 'TRAVELMEMO', font: '600 30px ' + font, line: 42, color: '#A66145', gap: 24 },
    { text: [data.date, data.city].filter(Boolean).join(' · '), font: '32px ' + font, line: 48, color: '#796B5D', gap: 24 },
    { text: data.place, font: '700 64px ' + font, line: 86, color: '#51463B', gap: 32 },
    { text: data.address, font: '32px ' + font, line: 48, color: '#796B5D', gap: 24 },
    { text: data.notes, font: '40px ' + font, line: 62, color: '#51463B', gap: 32 },
    { text: data.invitation ? '一起來使用 TravelMemo 吧！\n' + data.invitation : '', font: '28px ' + font, line: 42, color: '#796B5D', gap: 12 }
  ].map(b => { ctx.font = b.font; return { ...b, lines: b.text ? wrap(ctx, b.text, contentWidth) : [] } })
  const imageHeight = image ? 520 : 0
  const height = margin * 2 + imageHeight + (image ? 32 : 0) + blocks.reduce((n,b) => n + (b.lines.length ? b.lines.length * b.line + b.gap : 0), 0) + 32
  if (height > 6000) throw new Error('card too tall')
  canvas.width = width
  canvas.height = Math.max(height, 640)
  ctx.fillStyle = '#F6F1E7'
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.fillStyle = '#A66145'
  ctx.fillRect(0, 0, 18, canvas.height)
  ctx.textBaseline = 'top'
  let y = margin
  for (let i=0;i<blocks.length;i++) {
    const b = blocks[i]
    if (b.lines.length) {
      ctx.font = b.font
      ctx.fillStyle = b.color
      for (const line of b.lines) { ctx.fillText(line, margin, y); y += b.line }
      y += b.gap
    }
    if (i === 3 && image) {
      const scale = Math.min(contentWidth / image.width, imageHeight / image.height)
      const w = image.width * scale, h = image.height * scale
      ctx.drawImage(image, margin + (contentWidth - w)/2, y + (imageHeight-h)/2, w, h)
      y += imageHeight + 32
    }
  }
  ctx.strokeStyle = '#D8C9B9'
  ctx.lineWidth = 2
  ctx.beginPath()
  ctx.moveTo(margin, canvas.height - margin/2)
  ctx.lineTo(width-margin, canvas.height - margin/2)
  ctx.stroke()
  return new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('PNG unavailable')), 'image/png'))
}
