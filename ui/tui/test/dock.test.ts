import { expect, test } from "bun:test"
import { commandCatalog, filterCommands, searchCommands } from "../src/commands"
import { dockGeometry, matchSegments } from "../src/ui/dock"

test("dock reserves exact shared geometry and stays within terminal bounds", () => {
  expect(
    dockGeometry({
      columns: 100,
      lines: 32,
      left: 14,
      width: 72,
      bottom: 17,
      count: 44,
      maxRows: 10,
    }),
  ).toEqual({ left: 14, width: 72, bottom: 17, rows: 10, chrome: 2, height: 12 })
  for (let columns = 1; columns <= 140; columns++) {
    for (let lines = 1; lines <= 40; lines++) {
      const box = dockGeometry({
        columns,
        lines,
        bottom: 20,
        left: 2,
        width: columns - 4,
        count: 44,
        maxRows: 10,
      })
      expect(box.left + box.width).toBeLessThanOrEqual(columns)
      expect(box.bottom + box.height).toBeLessThanOrEqual(lines)
      expect(box.height).toBe(box.rows + box.chrome)
    }
  }
})
test("palette includes custom commands and searches descriptions without changing slash matching", () => {
  const extra = [
    { name: "/my-command", description: "quokka-token" },
    { name: "/models", description: "duplicate" },
  ]
  expect(commandCatalog(extra).filter((item) => item.name === "/models")).toHaveLength(1)
  expect(searchCommands("quokka-token", extra).map((item) => item.name)).toEqual(["/my-command"])
  expect(filterCommands("quokka-token", extra)).toEqual([])
  expect(searchCommands("models", extra)[0]?.name).toBe("/models")
})
test("highlight preserves every character and marks only complete matches", () => {
  const segments = matchSegments("/models", "mod")
  expect(segments.map((segment) => segment.text).join("")).toBe("/models")
  expect(
    segments
      .filter((segment) => segment.match)
      .map((segment) => segment.text)
      .join(""),
  ).toBe("mod")
  expect(matchSegments("/models", "missing")).toEqual([{ text: "/models", match: false }])
})
