import { expect, test } from "bun:test"
import { effortLevel, floatBounds } from "../src/ui/float"

test("Zen Float never exceeds the viewport and stays centered", () => {
  for (let width = 1; width <= 160; width++) {
    for (let height = 1; height <= 60; height++) {
      const b = floatBounds(width, height, 78, 22)
      expect(b.width).toBeGreaterThan(0)
      expect(b.height).toBeGreaterThan(0)
      expect(b.left + b.width).toBeLessThanOrEqual(width)
      expect(b.top + b.height).toBeLessThanOrEqual(height)
      expect(Math.abs(width - b.width - 2 * b.left)).toBeLessThanOrEqual(1)
      expect(Math.abs(height - b.height - 2 * b.top)).toBeLessThanOrEqual(1)
      expect(b.contentWidth).toBeGreaterThan(0)
    }
  }
})

test("effort meter uses ordinal levels, not invented percentages", () => {
  expect(["off", "minimal", "low", "medium", "high", "xhigh", "max"].map(effortLevel)).toEqual([
    0, 1, 2, 3, 4, 5, 6,
  ])
  expect(effortLevel("unknown")).toBeNull()
})
