/** Wrap by terminal cells, without dropping text or splitting grapheme clusters. */
const graphemes = new Intl.Segmenter(undefined, { granularity: "grapheme" })

export function wrapMessageCells(value: string, columns: number): string[] {
  const width = Math.max(2, Math.floor(columns))
  const words = value.trim().split(/\s+/).filter(Boolean)
  if (!words.length) return [""]
  const lines: string[] = []
  let current = ""
  let used = 0
  const flush = () => {
    if (current) lines.push(current)
    current = ""
    used = 0
  }
  for (const word of words) {
    const size = Bun.stringWidth(word)
    if (current && used + 1 + size > width) flush()
    if (size <= width) {
      current += current ? ` ${word}` : word
      used = Bun.stringWidth(current)
      continue
    }
    for (const { segment } of graphemes.segment(word)) {
      const cells = Bun.stringWidth(segment)
      if (current && used + cells > width) flush()
      current += segment
      used += cells
    }
  }
  flush()
  return lines.length ? lines : [""]
}

export function tableNeedsStack(columns: number, width: number): boolean {
  return columns * 8 + Math.max(0, columns - 1) * 2 > width
}
