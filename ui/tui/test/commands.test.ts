import { expect, test } from "bun:test"

import {
  defaultKeybinds,
  filterCommands,
  formatBinding,
  fuzzyMatch,
  helpText,
  renderCommandBody,
} from "../src/commands"
import { maskedSecret, pickChatModel, windowStart } from "../src/util"

test("slash filtering keeps matching commands while typing", () => {
  for (const query of ["/", "/c", "/co", "/con", "/connect", "/th", "/theme"]) {
    expect(filterCommands(query).length).toBeGreaterThan(0)
  }
  expect(filterCommands("/con").map((command) => command.name)).toContain("/connect")
  expect(filterCommands("/theme").map((command) => command.name)).toContain("/theme")
  for (const name of [
    "/effort",
    "/tree",
    "/permissions",
    "/reasoning",
    "/update",
    "/paste-image",
    "/quit",
  ]) {
    expect(filterCommands("").map((command) => command.name)).toContain(name)
  }
  const names = filterCommands("").map((command) => command.name)
  for (const removed of ["/evolve", "/rollback", "/pause", "/resume"]) {
    expect(names).not.toContain(removed)
  }
})

test("ctrl+c is copy-only and quit is a command", () => {
  expect(defaultKeybinds.copy).toBe("ctrl+c")
  expect("exit" in defaultKeybinds).toBe(false)
  expect(helpText).toContain("Ctrl+C         copy selection")
  expect(helpText).toContain("/quit          exit siwah")
  expect(helpText).not.toContain("twice to exit")
})

test("key bindings format consistently for display", () => {
  expect(formatBinding("escape")).toBe("Esc")
  expect(formatBinding("ctrl+c")).toBe("Ctrl+C")
  expect(formatBinding("shift+tab")).toBe("Shift+Tab")
  expect(formatBinding("alt+enter")).toBe("Alt+Enter")
  expect(formatBinding("pagedown")).toBe("PageDown")
  expect(formatBinding("q")).toBe("Q")
})

test("fuzzy matching ignores the leading slash", () => {
  expect(fuzzyMatch("co", "connect")).toBeGreaterThan(0)
  expect(fuzzyMatch("zzz", "connect")).toBe(-1)
})

test("list windows keep the selected row visible", () => {
  expect(windowStart(0, 20, 7)).toBe(0)
  expect(windowStart(10, 20, 7)).toBe(7)
  expect(windowStart(19, 20, 7)).toBe(13)
  expect(windowStart(3, 5, 7)).toBe(0)
})

test("secrets are masked for display", () => {
  expect(maskedSecret("")).toBe("(empty)")
  expect(maskedSecret("sk-test-key")).toBe("***********")
  expect(maskedSecret("x".repeat(70))).toContain("…")
})

test("auto-selection skips non-chat models", () => {
  expect(
    pickChatModel("openai", [
      { id: "text-embedding-3-small" },
      { id: "whisper-1" },
      { id: "gpt-4o", supports_tools: true },
    ]),
  ).toBe("openai/gpt-4o")
  expect(
    pickChatModel("mock", [
      { id: "chat-no-tools", supports_tools: false },
      { id: "chat-tools", supports_tools: true },
    ]),
  ).toBe("mock/chat-tools")
  expect(pickChatModel("mock", [])).toBeNull()
})

test("custom command arguments support positionals, defaults, and slices", () => {
  const body =
    "first=$1 second=$" +
    "{2:-fallback} all=$@ slice=$" +
    "{@:2:2} default=$" +
    "{@:-none} raw=$ARGUMENTS"
  const rendered = renderCommandBody(body, '"one two" three four five')
  expect(rendered).toContain("first=one two")
  expect(rendered).toContain("second=three")
  expect(rendered).toContain("all=one two three four five")
  expect(rendered).toContain("slice=three four")
  expect(rendered).toContain("default=one two three four five")
  expect(rendered).toContain("raw=one two three four five")
  expect(renderCommandBody("plain body", "extra")).toBe("plain body\n\nextra")
})
