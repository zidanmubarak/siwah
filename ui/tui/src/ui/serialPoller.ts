/** A single-flight periodic task. Reactive enable/disable never creates a second request. */
export type SchedulePoll = (callback: () => void, delay: number) => () => void

const scheduleTimeout: SchedulePoll = (callback, delay) => {
  const timer = setTimeout(callback, delay)
  return () => clearTimeout(timer)
}

export function createSerialPoller(
  task: () => Promise<void>,
  interval = 2000,
  schedule: SchedulePoll = scheduleTimeout,
) {
  let enabled = false
  let disposed = false
  let running = false
  let cancelPending: (() => void) | undefined

  const arm = () => {
    if (disposed || !enabled || running || cancelPending) return
    cancelPending = schedule(() => {
      cancelPending = undefined
      if (disposed || !enabled || running) return
      running = true
      void run()
    }, interval)
  }
  async function run() {
    try {
      await task()
    } catch {
      // Quiet background work should not surface an unhandled rejection.
    } finally {
      running = false
      arm()
    }
  }
  const stopTimer = () => {
    cancelPending?.()
    cancelPending = undefined
  }
  return {
    setEnabled(value: boolean) {
      if (disposed || enabled === value) return
      enabled = value
      if (enabled) arm()
      else stopTimer()
    },
    dispose() {
      disposed = true
      enabled = false
      stopTimer()
    },
  }
}
