export type ContextReading = {
  tokens: number | null
  window: number | null
  percent: number | null
  estimated?: boolean
}

export type PulseLevel = "normal" | "high" | "critical" | "unknown"

export function contextPulse(reading: ContextReading, segments: number) {
  const valid = (value: number | null): value is number =>
    value !== null && Number.isFinite(value) && value >= 0
  const window = valid(reading.window) && reading.window > 0 ? reading.window : null
  const tokens = valid(reading.tokens) ? reading.tokens : null
  const raw =
    window === null
      ? null
      : valid(reading.percent)
        ? reading.percent
        : tokens === null
          ? null
          : (tokens / window) * 100
  const percent = raw === null || !Number.isFinite(raw) ? null : Math.min(100, raw)
  const level: PulseLevel =
    percent === null ? "unknown" : percent >= 90 ? "critical" : percent >= 70 ? "high" : "normal"
  const count = Number.isFinite(segments) ? Math.max(1, Math.floor(segments)) : 1
  // Do not show a completely full gauge before the context actually reaches 100%.
  const filled =
    percent === null || percent === 0
      ? 0
      : percent >= 100
        ? count
        : Math.min(count - 1, Math.max(1, Math.round((percent / 100) * count)))
  const label =
    percent === null
      ? "—"
      : `${reading.estimated ? "~" : ""}${percent >= 100 ? 100 : Math.floor(percent)}%`
  return {
    percent,
    tokens,
    window,
    level,
    count,
    filled,
    label,
    estimated: reading.estimated === true,
  }
}
