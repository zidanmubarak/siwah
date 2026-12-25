import { expect, test } from "bun:test"
import {
  ledgerAction,
  ledgerColumns,
  ledgerShellPreview,
  terminalAction,
  terminalDuration,
  terminalErrorExcerpt,
  terminalFileTarget,
  terminalStatus,
} from "../src/ui/terminalTool"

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

test("path-based tools keep file target clipping including lsp tools", () => {
  for (const name of [
    "read_file",
    "write_file",
    "edit_file",
    "read_notebook",
    "edit_notebook",
    "list_dir",
    "view_image",
    "read_pdf",
    "lsp_diagnostics",
    "lsp_definition",
    "lsp_hover",
    "lsp_rename",
  ])
    expect(terminalFileTarget(name)).toBe(true)
  expect(terminalFileTarget("bash")).toBe(false)
  expect(terminalFileTarget("grep")).toBe(false)
  expect(terminalFileTarget("mcp_custom")).toBe(false)
})

test("all status markers use distinct glyphs and distinct theme tones", () => {
  const states = ["running", "ok", "error", "cancelled", "skipped"] as const
  expect(new Set(states.map((state) => terminalStatus(state).symbol))).toEqual(
    new Set(["◌", "●", "×", "!", "–"]),
  )
  expect(states.map((state) => terminalStatus(state).symbol)).toEqual(["◌", "●", "×", "!", "–"])
  expect(new Set(states.map((state) => terminalStatus(state).tone)).size).toBe(5)
  expect(terminalStatus("running").tone).toBe("accent")
  expect(terminalStatus("ok").tone).toBe("success")
  expect(terminalStatus("error").tone).toBe("error")
  expect(terminalStatus("cancelled").tone).toBe("warning")
  expect(terminalStatus("skipped").tone).toBe("dim")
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

test("ledger labels are compact without changing unknown tool names", () => {
  expect(ledgerAction("$", "bash")).toBe("bash")
  expect(ledgerAction("Read", "read_file")).toBe("read")
  expect(ledgerAction("MCP_Custom", "MCP_Custom")).toBe("MCP_Custom")
})

test("ledger column budgets fit the available width", () => {
  for (let width = 24; width <= 220; width++) {
    for (let reserved = 0; reserved <= Math.min(30, width - 3); reserved++) {
      const columns = ledgerColumns(width, 18, reserved)
      expect(columns.action).toBeGreaterThanOrEqual(0)
      expect(columns.target).toBeGreaterThanOrEqual(0)
      expect(columns.action + columns.target + reserved + 3).toBeLessThanOrEqual(width)
    }
  }
})

test("collapsed errors choose an actual diagnostic from output", () => {
  expect(
    terminalErrorExcerpt(null, [
      "Traceback",
      "ModuleNotFoundError: No module named 'siwah'",
      "",
      "",
    ]),
  ).toBe("ModuleNotFoundError: No module named 'siwah'")
  expect(terminalErrorExcerpt("Command failed", ["error: script exited", "summary"])).toBe(
    "error: script exited",
  )
  expect(terminalErrorExcerpt("actual failure\nsecond line", [])).toBe("actual failure")
  expect(terminalErrorExcerpt("\x1b[31mactual failure\x1b[0m", [])).toBe("actual failure")
  expect(terminalErrorExcerpt(null, ["\x1b[31mError: boom\x1b[0m"])).toBe("Error: boom")
  expect(terminalErrorExcerpt(null, [])).toBe("")
})

test("shell previews omit only a literal cd to the current workspace", () => {
  const cwd = "D:/work/project"
  expect(ledgerShellPreview("cd /d/work/project && ls -la", cwd)).toBe("ls -la")
  expect(ledgerShellPreview('cd "D:/github/my repo" && bun test', "D:/github/my repo")).toBe(
    "bun test",
  )
  expect(ledgerShellPreview("cd -- '/home/me/repo' && git status", "/home/me/repo")).toBe(
    "git status",
  )
  expect(ledgerShellPreview("cd /other/project && pytest -q", cwd)).toBe("…/project › pytest -q")
  expect(ledgerShellPreview("cd /other/project && pytest -q")).toBe("…/project › pytest -q")
  expect(ledgerShellPreview("cd lacak-v4 && sed -n '1,80p' index.html", cwd)).toBe(
    "lacak-v4 › sed -n '1,80p' index.html",
  )
  for (const command of [
    "cd $HOME && ls",
    "cd .. && ls",
    "cd /repo; ls",
    "cd /repo || ls",
    "cd /repo &&",
    'cd "$(pwd)" && ls',
    "echo cd /repo && ls",
    "cd /repo/* && ls",
  ])
    expect(ledgerShellPreview(command, cwd)).toBe(command)
})
