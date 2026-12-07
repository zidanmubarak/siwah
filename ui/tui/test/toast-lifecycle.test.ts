import { expect, test } from "bun:test"
import { TuiStore } from "../src/state"

test("notification timers stay bounded and manual dismissal releases them", () => {
  const store = new TuiStore()
  const timers = (store as unknown as { toastTimers: Map<number, unknown> }).toastTimers
  try {
    for (let i = 0; i < 100; i++) store.notify(`Notification ${i}`, "error")
    expect(store.toasts()).toHaveLength(4)
    expect(timers.size).toBe(4)
    const id = store.toasts()[0]?.id
    if (id === undefined) throw new Error("Missing notification")
    store.dismissToast(id)
    expect(store.toasts()).toHaveLength(3)
    expect(timers.size).toBe(3)
    store.dismissToast(id)
    expect(timers.size).toBe(3)
    store.clearToasts()
    expect(store.toasts()).toHaveLength(0)
    expect(timers.size).toBe(0)
    store.notify("After clear", "info")
    expect(timers.size).toBe(1)
  } finally {
    store.clearToasts()
  }
})
