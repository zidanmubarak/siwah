import { describe, expect, test } from "bun:test"
import { contextPercentLabel, contextPulse } from "../src/ui/pulse"

describe("Zen Pulse context gauge", () => {
  test("uses the active context reading, not cumulative session tokens", () => {
    const pulse = contextPulse({ tokens: 460_000, window: 1_000_000, percent: null }, 16)
    expect(pulse.percent).toBe(46)
    expect(pulse.filled).toBe(7)
    expect(pulse.label).toBe("46%")
  })
  test("prefers the context event percentage and marks estimates", () => {
    expect(
      contextPulse({ tokens: 100, window: 1000, percent: 46, estimated: true }, 10).label,
    ).toBe("~46%")
  })
  test("unknown context never masquerades as zero", () => {
    for (const window of [null, 0, Number.NaN]) {
      const pulse = contextPulse({ tokens: 100, window, percent: 50 }, 10)
      expect(pulse.level).toBe("unknown")
      expect(pulse.label).toBe("—")
      expect(pulse.filled).toBe(0)
    }
    expect(contextPulse({ tokens: null, window: 1000, percent: null }, 10).level).toBe("unknown")
  })
  test("warning thresholds and full gauge", () => {
    const at = (percent: number) => contextPulse({ tokens: null, window: 1000, percent }, 10)
    expect(at(0).filled).toBe(0)
    expect(at(69.9).level).toBe("normal")
    expect(at(70).level).toBe("high")
    expect(at(90).level).toBe("critical")
    expect(at(99.9).filled).toBe(9)
    expect(at(100).filled).toBe(10)
    expect(at(150).label).toBe("100%")
  })
  test("percent labels use one rounded, clamped rule", () => {
    expect(contextPercentLabel(null)).toBe("—")
    expect(contextPercentLabel(undefined)).toBe("—")
    expect(contextPercentLabel(Number.NaN)).toBe("—")
    expect(contextPercentLabel(2.9)).toBe("3%")
    expect(contextPercentLabel(99.5)).toBe("100%")
    expect(contextPercentLabel(150)).toBe("100%")
    expect(contextPulse({ tokens: 2900, window: 100000, percent: null }, 10).label).toBe("3%")
    expect(contextPulse({ tokens: null, window: 1000, percent: 2.9 }, 10).label).toBe("3%")
    expect(contextPulse({ tokens: null, window: 1000, percent: 99.9 }, 10).label).toBe("100%")
  })
})
