import { expect, test } from "bun:test"
import { gateChoiceLabel, gateGeometry } from "../src/ui/gate"

test("gate widths remain within the viewport", () => {
  for (let columns = 1; columns <= 160; columns++) {
    for (let rows = 1; rows <= 60; rows++) {
      const g = gateGeometry(columns, rows)
      expect(g.width).toBeGreaterThanOrEqual(1)
      expect(g.width + 2 * (g.margin + g.padding)).toBeLessThanOrEqual(columns)
      expect(g.previewRows).toBeGreaterThanOrEqual(1)
      expect(g.optionRows).toBeGreaterThanOrEqual(1)
    }
  }
})

test("compact choices keep their explicit scope and shortcuts", () => {
  expect(gateChoiceLabel("s", "allow session", 20)).toBe("[s] session")
  expect(gateChoiceLabel("a", "always allow", 20)).toBe("[a] always")
  expect(gateChoiceLabel("d", "deny + reason", 20)).toBe("[d] deny")
  expect(gateChoiceLabel("o", "allow once", 80)).toBe(" [o] allow once ")
  expect(gateGeometry(40, 16).wideHeader).toBe(false)
  expect(gateGeometry(100, 30).wideHeader).toBe(true)
})
