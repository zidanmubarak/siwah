import { expect, test } from "bun:test"
import { terminalAction, terminalDuration, terminalStatus } from "../src/ui/terminalTool"

test("human readable labels preserve custom tools and distinguish file edits", () => {
  expect(terminalAction("read_file")).toBe("Read")
  expect(terminalAction("grep")).toBe("Search")
  expect(terminalAction("glob")).toBe("Find")
  expect(terminalAction("write_file", true)).toBe("Edit")
  expect(terminalAction("write_file")).toBe("Write")
  expect(terminalAction("edit_notebook", true)).toBe("Edit notebook")
  expect(terminalAction("bash")).toBe("$")
  expect(terminalAction("shell", false, true)).toBe("$")
  expect(terminalAction("mcp_custom")).toBe("mcp_custom")
  expect(terminalAction("toString")).toBe("toString")
})

test("status markers are distinct independently of colors", () => {
  const states = ["running", "ok", "error", "cancelled", "skipped"] as const
  expect(new Set(states.map((state) => terminalStatus(state).symbol)).size).toBe(5)
  expect(terminalStatus("ok").tone).toBe("success")
  expect(terminalStatus("error").tone).toBe("error")
})

test("duration uses measured values and never invents elapsed time", () => {
  expect(terminalDuration(0, "ok")).toBe("0ms")
  expect(terminalDuration(24, "ok")).toBe("24ms")
  expect(terminalDuration(1800, "ok")).toBe("1.8s")
  expect(terminalDuration(2100, "error")).toBe("2.1s")
  for (const value of [null, undefined, -1, NaN, Infinity]) {
    expect(terminalDuration(value, "ok")).toBe("")
  }
  expect(terminalDuration(900, "running")).toBe("")
  expect(terminalDuration(900, "skipped")).toBe("")
})
