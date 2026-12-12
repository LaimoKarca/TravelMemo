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
    'TravelMemo\n' + data.invitation
  ].filter(Boolean).join('\n\n')
}

function wrap(ctx: CanvasRenderingContext2D, text: string, width: number, balanceLastLine = true): string[] {
  const segmenter = typeof Intl.Segmenter === 'function'
    ? new Intl.Segmenter('zh-TW', { granularity: 'grapheme' }) : null
  return text.split(/\r?\n/).flatMap(paragraph => {
    if (!paragraph) return ['']
    const lines: string[] = []
    let line = ''
    const chars = segmenter ? Array.from(segmenter.segment(paragraph), part => part.segment) : Array.from(paragraph)
    for (const char of chars) {
      if (line && ctx.measureText(line + char).width > width) {
        const tail = line.match(/(?:\d+(?:[.,]\d+)*|[（「『【])$/u)?.[0]
        const carry = tail && tail !== line && (/[元年月日點人公里分秒折%％\d]/u.test(char) || /[（「『【]/u.test(tail))
          ? tail : /^[，。！？；：、）」』】…]/u.test(char) ? Array.from(line).at(-1)! : ''
        lines.push(line.slice(0, line.length - carry.length))
        line = carry + char
      } else line += char
    }
    // Keep short captions balanced, including trailing emoji and punctuation.
    if (balanceLastLine && lines.length && !paragraph.includes('://') && ctx.measureText(line).width < width * .35) {
      const last = lines.length - 1
      const previous = segmenter ? Array.from(segmenter.segment(lines[last]), part => part.segment) : Array.from(lines[last])
      while (previous.length > 1 && ctx.measureText(line).width < ctx.measureText(previous.join('')).width) {
        const next = previous.at(-1)! + line
        if (/^[，。！？；：、）」』】…]/u.test(next) || /[（「『【]$/u.test(previous.at(-2)!) ||
            (/\d$/u.test(previous.at(-2)!) && /^[元年月日點人公里分秒折%％\d]/u.test(next)) ||
            ctx.measureText(next).width > width) break
        line = next
        previous.pop()
      }
      lines[last] = previous.join('')
    }
    if (line) lines.push(line)
    return lines
  })
}

export function drawNoteLine(ctx: CanvasRenderingContext2D, text: string, x: number, y: number, width: number) {
  // Distribute spare space around CJK characters, keeping numbers and Latin words together.
  const line = text.trim()
  const runs = line.split(/([\p{Script=Han}\u3000-\u303f\uff01-\uff65]\p{M}*)/u).filter(Boolean)
  const widths = runs.map(run => ctx.measureText(run).width)
  const used = widths.reduce((sum, w) => sum + w, 0)
  const gap = (width - used) / Math.max(1, runs.length - 1)
  if (used < width * .85 || gap <= 0 || gap > 10 || runs.length < 2) {
    ctx.fillText(line, x, y)
    return
  }
  runs.forEach((run, i) => {
    ctx.fillText(run, x, y)
    x += widths[i] + gap
  })
}

export async function renderShareCard(data: SharePayload, image?: ImageBitmap): Promise<Blob> {
  if (Array.from(data.notes).length > 1000) throw new Error('notes too long')
  const logo = new Image()
  logo.src = '/travelmemo-mark.svg'
  await Promise.all([document.fonts?.ready, logo.decode()])
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('canvas unavailable')
  const width = 1080, margin = 76, contentWidth = width - 2 * margin
  const font = '"Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif'
  const maple = '#A45030', ink = '#382F28', muted = '#6C5B4D'
  const blocks = [
    { text: [data.date.replaceAll('-', '.'), data.city].filter(Boolean).join('  ·  '), font: '500 36px ' + font, line: 52, color: maple, gap: 20 },
    { text: data.place, font: '700 68px "Songti TC", "PMingLiU", serif', line: 96, color: ink, gap: 20 },
    { text: data.address, font: '34px ' + font, line: 52, color: muted, gap: 20 },
    { text: data.notes, balanceLastLine: false, font: '46px ' + font, line: 72, color: ink, gap: 36 },
  ].map(b => { ctx.font = b.font; return { ...b, lines: b.text ? wrap(ctx, b.text, contentWidth, b.balanceLastLine) : [] } })
  const scale = image ? Math.min(contentWidth / image.width, 1300 / image.height) : 0
  const photoHeight = image ? Math.round(image.height * scale) : 0
  const bodyHeight = blocks.reduce((n,b) => n + (b.lines.length ? b.lines.length * b.line + b.gap : 0), 0)
    + (image ? photoHeight + 56 : 0)
  const height = Math.max(640, margin + bodyHeight + 168)
  if (height > 6000) throw new Error('card too tall')
  canvas.width = width
  canvas.height = height
  ctx.fillStyle = '#EDE5D8'
  ctx.fillRect(0, 0, width, height)
  ctx.save()
  ctx.shadowColor = 'rgba(64,42,25,.18)'
  ctx.shadowBlur = 18
  ctx.shadowOffsetY = 6
  ctx.fillStyle = '#FFFCF5'
  ctx.fillRect(22, 20, width - 44, height - 44)
  ctx.restore()
  ctx.textBaseline = 'top'
  let y = (height - 168 - bodyHeight + margin) / 2
  if (image) {
    const w = image.width * scale
    const x = (width - w) / 2
    ctx.drawImage(image, x, y, w, photoHeight)
    ctx.strokeStyle = 'rgba(62,42,18,.13)'
    ctx.strokeRect(x, y, w, photoHeight)
    y += photoHeight + 56
  }
  for (const block of blocks) {
    if (block.lines.length) {
      ctx.font = block.font
      ctx.fillStyle = block.color
      for (const line of block.lines) {
        if (block.balanceLastLine === false) drawNoteLine(ctx, line, margin, y, contentWidth)
        else ctx.fillText(line, margin, y)
        y += block.line
      }
      y += block.gap
    }

  }

  // A short trail leads to the signature, outside the personal content.
  const baseline = height - 102
  const right = width - margin - 110
  const url = data.invitation.replace(/^https?:\/\//, '').replace(/\/$/, '')
  ctx.drawImage(logo, width - margin - 90, baseline - 45, 90, 90)
  ctx.textAlign = 'right'
  ctx.textBaseline = 'middle'
  ctx.fillStyle = maple
  ctx.font = '700 40px ' + font
  ctx.fillText('TravelMemo', right, baseline - 23)
  const brandWidth = ctx.measureText('TravelMemo').width
  ctx.fillStyle = muted
  ctx.font = '32px ' + font
  const linkWidth = Math.min(610, ctx.measureText(url).width)
  ctx.fillText(url, right, baseline + 25, 610)
  ctx.fillStyle = maple
  const end = right - Math.max(brandWidth, linkWidth) - 44
  ctx.strokeStyle = '#C2A48C'
  ctx.lineWidth = 3
  ctx.setLineDash([9, 11])
  ctx.beginPath()
  ctx.moveTo(margin, baseline)
  ctx.bezierCurveTo(margin + (end - margin) * .35, baseline - 62, margin + (end - margin) * .65, baseline + 58, end, baseline)
  ctx.stroke()
  for (const x of [margin, end]) {
    ctx.beginPath()
    ctx.arc(x, baseline, 8, 0, Math.PI * 2)
    ctx.fill()
  }
  return new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('PNG unavailable')), 'image/png'))
}
