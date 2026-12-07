/** Presentation-only task counts; unknown states are never treated as completed. */
export function taskProgress(items: readonly { status: string }[], segments = 10) {
  const total = items.length
  const done = items.filter((item) => item.status === "done").length
  const active = items.filter((item) => item.status === "in_progress").length
  const blocked = items.filter((item) => item.status === "blocked").length
  const pending = total - done - active - blocked
  const count = Number.isFinite(segments) ? Math.max(1, Math.floor(segments)) : 10
  const percent =
    total === 0 ? 0 : done === total ? 100 : Math.min(99, Math.round((done * 100) / total))
  const filled =
    done === 0
      ? 0
      : done === total
        ? count
        : Math.min(count - 1, Math.round((done / total) * count))
  return { total, done, active, blocked, pending, percent, filled, count }
}

export function toastDuration(tone: "success" | "info" | "warning" | "error"): number {
  return { success: 3000, info: 4500, warning: 7000, error: 10000 }[tone]
}

/** Zero available rows means no overlay, rather than covering the dock. */
export function toastGeometry(columns: number, lines: number, dock: number) {
  const right = columns >= 8 ? 2 : 0
  const top = lines >= 12 ? 3 : 0
  const width = Math.max(0, Math.min(52, columns - right * 2))
  const height = Math.max(0, lines - top - Math.max(0, Math.ceil(dock)))
  return { right, top, width, height }
}
