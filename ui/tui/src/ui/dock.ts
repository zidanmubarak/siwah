export type DockRequest = {
  columns: number
  lines: number
  bottom: number
  left: number
  width: number
  count: number
  maxRows: number
}

export function dockGeometry(request: DockRequest) {
  const columns = Math.max(0, Math.floor(request.columns))
  const lines = Math.max(0, Math.floor(request.lines))
  const left = columns <= 4 ? 0 : Math.max(0, Math.min(Math.floor(request.left), columns - 1))
  const width = Math.min(Math.max(1, Math.floor(request.width)), columns - left)
  if (!width || !lines) return { left, width, bottom: 0, rows: 0, chrome: 0, height: 0 }
  // If the dock is too tall, allow the overlay to cover part of it rather than
  // positioning the selected row off-screen. No layout nodes are reparented.
  const bottom = Math.max(0, Math.min(Math.floor(request.bottom), lines - Math.min(3, lines)))
  const available = lines - bottom
  const chrome = Math.min(2, Math.max(0, available - 1))
  const rows = Math.max(
    1,
    Math.min(Math.max(1, request.count), Math.max(1, request.maxRows), available - chrome),
  )
  return { left, width, bottom, rows, chrome, height: rows + chrome }
}

/** Highlight only a full subsequence match within the displayed text. */
export function matchSegments(value: string, query: string): { text: string; match: boolean }[] {
  const needle = Array.from(
    query
      .trim()
      .replace(/^[/@]+/, "")
      .toLowerCase(),
  )
  const chars = Array.from(value)
  const matched = new Set<number>()
  let cursor = 0
  for (const ch of needle) {
    while (cursor < chars.length && chars[cursor].toLowerCase() !== ch) cursor++
    if (cursor >= chars.length) return [{ text: value, match: false }]
    matched.add(cursor++)
  }
  const segments: { text: string; match: boolean }[] = []
  chars.forEach((text, i) => {
    const match = matched.has(i)
    const last = segments[segments.length - 1]
    if (last && last.match === match) last.text += text
    else segments.push({ text, match })
  })
  return segments
}
