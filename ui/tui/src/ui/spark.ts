/** Local monotonic clock, independent of provider token/phase events. */
export type RunClock = { session: string; run: string | null; started: number }

export function advanceRunClock(
  previous: RunClock | null,
  running: boolean,
  session: string,
  run: string | null,
  now: number,
): RunClock | null {
  if (!running) return null
  if (!previous || previous.session !== session || (previous.run && run && previous.run !== run)) {
    return { session, run, started: now }
  }
  return { ...previous, run: run ?? previous.run }
}

export function elapsedLabel(started: number, now: number): string {
  const seconds = Math.max(0, Math.floor((now - started) / 1000))
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`
}
