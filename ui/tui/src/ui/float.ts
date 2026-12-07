/** Bounds are in terminal cells; no minimum is allowed to exceed the viewport. */
export function floatBounds(columns: number, rows: number, desiredWidth = 76, desiredHeight = 22) {
  const cols = Math.max(1, Math.floor(columns))
  const lines = Math.max(1, Math.floor(rows))
  const width = Math.min(cols, Math.max(1, Math.min(desiredWidth, cols - (cols >= 12 ? 4 : 0))))
  const height = Math.min(
    lines,
    Math.max(1, Math.min(desiredHeight, lines - (lines >= 12 ? 4 : 0))),
  )
  const paddingX = width >= 40 ? 2 : width >= 12 ? 1 : 0
  const contentWidth = Math.max(1, width - paddingX * 2 - (width >= 12 ? 2 : 0))
  return {
    width,
    height,
    left: Math.floor((cols - width) / 2),
    top: Math.floor((lines - height) / 2),
    paddingX,
    contentWidth,
  }
}

/** Ordinal indicator only, not a numeric reasoning budget. */
export function effortLevel(value: string): number | null {
  const levels = ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
  const index = levels.indexOf(value)
  return index < 0 ? null : index
}
