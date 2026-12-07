import { expect, test } from "bun:test"
import { createSerialPoller, type SchedulePoll } from "../src/ui/serialPoller"

function manualClock() {
  const pending = new Set<() => void>()
  const schedule: SchedulePoll = (callback) => {
    pending.add(callback)
    return () => {
      pending.delete(callback)
    }
  }
  return {
    pending,
    schedule,
    tick() {
      for (const callback of [...pending]) {
        pending.delete(callback)
        callback()
      }
    },
  }
}
const settle = async () => {
  await Promise.resolve()
  await Promise.resolve()
}

test("repeated enables do not reset the timer or overlap a slow request", async () => {
  const clock = manualClock()
  let calls = 0
  let finish: (() => void) | undefined
  const poller = createSerialPoller(
    () => {
      calls++
      return new Promise<void>((resolve) => {
        finish = resolve
      })
    },
    2000,
    clock.schedule,
  )
  poller.setEnabled(true)
  poller.setEnabled(true)
  expect(clock.pending.size).toBe(1)
  clock.tick()
  expect(calls).toBe(1)
  poller.setEnabled(false)
  poller.setEnabled(true)
  clock.tick()
  expect(calls).toBe(1)
  expect(clock.pending.size).toBe(0)
  finish?.()
  await settle()
  expect(clock.pending.size).toBe(1)
  clock.tick()
  expect(calls).toBe(2)
  poller.dispose()
  finish?.()
  await settle()
  expect(clock.pending.size).toBe(0)
})

test("disabled and disposed pollers never schedule a follow-up", async () => {
  const clock = manualClock()
  let calls = 0
  const poller = createSerialPoller(
    async () => {
      calls++
      throw new Error("offline")
    },
    2000,
    clock.schedule,
  )
  poller.setEnabled(true)
  poller.setEnabled(false)
  clock.tick()
  expect(calls).toBe(0)
  poller.setEnabled(true)
  clock.tick()
  await settle()
  expect(calls).toBe(1)
  expect(clock.pending.size).toBe(1)
  poller.dispose()
  poller.setEnabled(true)
  clock.tick()
  expect(clock.pending.size).toBe(0)
  expect(calls).toBe(1)
})
