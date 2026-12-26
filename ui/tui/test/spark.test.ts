import { expect, test } from "bun:test"
import { advanceRunClock, elapsedLabel } from "../src/ui/spark"

test("run clock starts before the server run ID and keeps its origin when the ID arrives", () => {
  const first = advanceRunClock(null, true, "session-a", null, 1000)
  const admitted = advanceRunClock(first, true, "session-a", "run-a", 3000)
  expect(admitted).toEqual({ session: "session-a", run: "run-a", started: 1000 })
  if (!admitted) throw new Error("run clock was not admitted")
  expect(elapsedLabel(admitted.started, 12999)).toBe("11s")
})

test("run clock resets on run or session change and clears on idle", () => {
  const old = advanceRunClock(null, true, "session-a", "run-a", 1000)
  expect(advanceRunClock(old, true, "session-a", "run-b", 4000)?.started).toBe(4000)
  expect(advanceRunClock(old, true, "session-b", "run-a", 5000)?.started).toBe(5000)
  expect(advanceRunClock(old, false, "session-a", null, 6000)).toBeNull()
})

test("elapsed time is monotonic formatted and never negative", () => {
  expect(elapsedLabel(1000, 0)).toBe("0s")
  expect(elapsedLabel(0, 59999)).toBe("59s")
  expect(elapsedLabel(0, 61000)).toBe("1m 1s")
  expect(elapsedLabel(0, 3720000)).toBe("1h 2m")
})
