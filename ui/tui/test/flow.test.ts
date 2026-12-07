import { expect, test } from "bun:test"
import { taskProgress, toastDuration, toastGeometry } from "../src/flow"

test("task progress reflects actual done tasks and counts blocked tasks separately", () => {
  expect(
    taskProgress([
      { status: "done" },
      { status: "in_progress" },
      { status: "blocked" },
      { status: "pending" },
    ]),
  ).toEqual({
    total: 4,
    done: 1,
    active: 1,
    blocked: 1,
    pending: 1,
    percent: 25,
    count: 10,
    filled: 3,
  })
  expect(taskProgress([]).percent).toBe(0)
  expect(
    taskProgress(
      Array.from({ length: 1000 }, (_, i) => ({ status: i === 999 ? "blocked" : "done" })),
    ).percent,
  ).toBe(99)
  expect(taskProgress([{ status: "done" }]).filled).toBe(10)
})

test("toast lifetime is severity-specific", () => {
  expect(
    ["success", "info", "warning", "error"].map((tone) =>
      toastDuration(tone as Parameters<typeof toastDuration>[0]),
    ),
  ).toEqual([3000, 4500, 7000, 10000])
})

test("toast geometry never overlaps the measured dock", () => {
  for (let columns = 1; columns <= 160; columns += 1) {
    for (let lines = 1; lines <= 48; lines += 1) {
      for (const dock of [0, 5, 12, lines, lines + 1]) {
        const bounds = toastGeometry(columns, lines, dock)
        expect(bounds.width + bounds.right).toBeLessThanOrEqual(columns)
        expect(bounds.height).toBeGreaterThanOrEqual(0)
        if (bounds.height > 0) expect(bounds.top + bounds.height + dock).toBeLessThanOrEqual(lines)
      }
    }
  }
})
