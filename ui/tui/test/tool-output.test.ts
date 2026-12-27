import { expect, test } from "bun:test"
import type { EventEnvelope } from "../src/api/client"
import { hydrateMessages, TuiStore } from "../src/state"
import { boundTail, createTerminalStreamSanitizer, sanitizeTerminalText } from "../src/terminalText"
import { terminalStatus } from "../src/ui/terminalTool"
import {
  dedupeToolErrorOutput,
  formatToolOutput,
  MAX_LIVE_PROGRESS_CHARS,
  stripReadFileLineNumbers,
} from "../src/ui/toolOutput"

type Internals = { handleEvent: (event: Partial<EventEnvelope>) => void }
const internal = (store: TuiStore) => store as unknown as Internals

test("JSON output is pretty-printed and marked as JSON", () => {
  const result = formatToolOutput('{"b":2,"a":[1,true]}')
  expect(result.kind).toBe("json")
  expect(result.language).toBe("json")
  expect(result.lines).toEqual(["{", '  "b": 2,', '  "a": [', "    1,", "    true", "  ]", "}"])
})

test("JSON arrays and whitespace-padded output are formatted too", () => {
  const result = formatToolOutput('\n  [1, {"a": 2}]  \n')
  expect(result.kind).toBe("json")
  expect(result.language).toBe("json")
  expect(result.lines).toEqual(["[", "  1,", "  {", '    "a": 2', "  }", "]"])
})

test("escaped JSON strings and notebook JSON are decoded and pretty-printed", () => {
  const escaped = formatToolOutput(JSON.stringify('{"a":[1,true]}'))
  expect(escaped.kind).toBe("json")
  expect(escaped.language).toBe("json")
  expect(escaped.lines).toEqual(["{", '  "a": [', "    1,", "    true", "  ]", "}"])

  const notebook = formatToolOutput(
    JSON.stringify({
      nbformat: 4,
      nbformat_minor: 5,
      metadata: {},
      cells: [{ cell_type: "markdown", id: "intro", source: ["# Title\n"] }],
    }),
  )
  expect(notebook.kind).toBe("json")
  expect(notebook.lines).toContain('  "nbformat": 4,')
  expect(notebook.lines).toContain('      "cell_type": "markdown",')
  expect(notebook.source).toBe(notebook.lines.join("\n"))
})

test("escaped plain JSON strings render as unescaped text", () => {
  const result = formatToolOutput(JSON.stringify("first line\nsecond line"))
  expect(result.kind).toBe("text")
  expect(result.language).toBe("text")
  expect(result.lines).toEqual(["first line", "second line"])
})

test("invalid JSON and ANSI output stay safe text", () => {
  const result = formatToolOutput("\u001b[31mnot json\u001b[0m\nnext")
  expect(result.kind).toBe("text")
  expect(result.lines).toEqual(["not json", "next"])
  expect(sanitizeTerminalText("\u001b]8;;https://x\u0007link\u001b]8;;\u0007")).toBe("link")
  expect(boundTail("abcdef", 3)).toBe("def")
})

test("text output strips trailing newlines and preserves blank lines", () => {
  const result = formatToolOutput("alpha\r\n\r\nbeta\r\n")
  expect(result.kind).toBe("text")
  expect(result.language).toBe("text")
  expect(result.lines).toEqual(["alpha", "", "beta"])
  expect(result.source).toBe("alpha\n\nbeta")
  expect(formatToolOutput("").lines).toEqual([])
})

test("sanitizeTerminalText removes OSC, CSI and controls while keeping layout whitespace", () => {
  expect(sanitizeTerminalText("\u001b[1;31mred\u001b[0m\tok\nnext\r\u0000")).toBe("red\tok\nnext")
  expect(sanitizeTerminalText("\u001b]0;title\u001b\\safe")).toBe("safe")
  expect(boundTail("abcdef", 3)).toBe("def")
  expect(boundTail("abc", 10)).toBe("abc")
  expect(boundTail("abc", 0)).toBe("")
})

test("streaming sanitizer carries split CSI and OSC sequences across chunks", () => {
  const sanitizer = createTerminalStreamSanitizer()
  expect(sanitizer.push("plain \u001b[3")).toBe("plain ")
  expect(sanitizer.push("1mred\u001b[0")).toBe("red")
  expect(sanitizer.push("m done")).toBe(" done")
  expect(sanitizer.push("\u001b]8;;https://")).toBe("")
  expect(sanitizer.push("x\u0007link\u001b]8;;")).toBe("link")
  expect(sanitizer.push("\u001b\\ tail")).toBe(" tail")
})

test("tool.progress sanitizes escape sequences split across events per tool", () => {
  const store = new TuiStore()
  const push = (seq: number, type: string, data: Record<string, unknown>) =>
    internal(store).handleEvent({ seq, type, data })
  push(1, "tool.start", {
    message_id: "msg",
    tool_call_id: "call-a",
    name: "bash",
    arguments_summary: "a",
  })
  push(2, "tool.start", {
    message_id: "msg",
    tool_call_id: "call-b",
    name: "bash",
    arguments_summary: "b",
  })
  push(3, "tool.progress", { tool_call_id: "call-a", chunk: "a\u001b[3" })
  push(4, "tool.progress", { tool_call_id: "call-b", chunk: "b\u001b]8;;https://" })
  push(5, "tool.progress", { tool_call_id: "call-a", chunk: "1mred" })
  push(6, "tool.progress", { tool_call_id: "call-b", chunk: "x\u0007link" })
  push(7, "tool.progress", { tool_call_id: "call-b", chunk: "\u001b]8;;\u001b\\done" })
  const tools = store.messages()[0]?.toolCalls ?? []
  expect(tools.find((tool) => tool.id === "call-a")?.output).toBe("ared")
  expect(tools.find((tool) => tool.id === "call-b")?.output).toBe("blinkdone")
})

test("read_file output strips backend line numbers and preserves offset start", () => {
  expect(stripReadFileLineNumbers(["    1  def add(a, b):", "    2      return a - b"])).toEqual({
    lines: ["def add(a, b):", "    return a - b"],
    start: 1,
    stripped: true,
  })
  expect(stripReadFileLineNumbers(["   41  x = 1", "   42  y = 2"])).toEqual({
    lines: ["x = 1", "y = 2"],
    start: 41,
    stripped: true,
  })
  const fallback = ["    1  x", "no number"]
  expect(stripReadFileLineNumbers(fallback)).toEqual({
    lines: fallback,
    start: 1,
    stripped: false,
  })
  const placeholder = ["(empty or offset beyond end of file)"]
  expect(stripReadFileLineNumbers(placeholder)).toEqual({
    lines: placeholder,
    start: 1,
    stripped: false,
  })
  expect(stripReadFileLineNumbers([])).toEqual({ lines: [], start: 1, stripped: false })
})

test("failed tool results deduplicate repeated error output without hiding distinct details", () => {
  expect(dedupeToolErrorOutput("boom", "boom")).toEqual({ error: "", output: "boom" })
  expect(dedupeToolErrorOutput("boom", "prefix boom suffix")).toEqual({
    error: "",
    output: "prefix boom suffix",
  })
  expect(dedupeToolErrorOutput("boom detail", "boom")).toEqual({ error: "boom detail", output: "" })
  expect(dedupeToolErrorOutput("boom", "log line")).toEqual({ error: "boom", output: "log line" })
  expect(dedupeToolErrorOutput("", "log line")).toEqual({ error: "", output: "log line" })
  expect(dedupeToolErrorOutput("boom", "   ")).toEqual({ error: "boom", output: "   " })
})

test("tool status glyphs are distinct", () => {
  expect(
    new Set(
      ["running", "ok", "error", "cancelled", "skipped"].map(
        (s) => terminalStatus(s as never).symbol,
      ),
    ).size,
  ).toBe(5)
})

test("live tool progress is bounded and final output is sanitized", () => {
  const store = new TuiStore()
  const push = (seq: number, type: string, data: Record<string, unknown>) =>
    internal(store).handleEvent({ seq, type, data })
  push(1, "tool.start", {
    message_id: "msg",
    tool_call_id: "call",
    name: "bash",
    arguments_summary: "\u001b[31m$ echo hi\u001b[0m",
  })
  expect(store.messages()[0]?.toolCalls[0]?.summary).toBe("$ echo hi")

  push(2, "tool.progress", {
    tool_call_id: "call",
    chunk: "x".repeat(MAX_LIVE_PROGRESS_CHARS + 1_000),
  })
  push(3, "tool.progress", { tool_call_id: "call", chunk: "\u001b[32mnewest chunk\u001b[0m" })
  const live = store.messages()[0]?.toolCalls[0]
  expect(live?.output.length).toBeLessThanOrEqual(MAX_LIVE_PROGRESS_CHARS)
  expect(live?.output.endsWith("newest chunk")).toBe(true)
  expect(live?.output).not.toContain("\u001b")

  push(4, "tool.end", {
    message_id: "msg",
    tool_call_id: "call",
    name: "bash",
    status: "error",
    output: "\u001b[32mok\u001b[0m\nline",
    error: "\u001b[31mboom\u001b[0m",
    duration_ms: 5,
  })
  const done = store.messages()[0]?.toolCalls[0]
  expect(done?.status).toBe("error")
  expect(done?.output).toBe("ok\nline")
  expect(done?.error).toBe("boom")
})

test("hydrated tool summaries, errors and outputs are sanitized", () => {
  const messages = hydrateMessages([
    {
      id: "answer",
      seq: 1,
      role: "assistant",
      content: "",
      created_at: "2026-01-01T00:00:00Z",
      tool_calls: [
        {
          id: "call",
          name: "bash",
          arguments: { command: "\u001b[31mecho hi\u001b[0m" },
          arguments_valid: true,
        },
        {
          id: "fallback",
          name: "read_file",
          arguments: { path: "src/app.py" },
          arguments_valid: true,
        },
      ],
      tool_outcomes: {
        call: { status: "error", error: "\u001b[31mfailed\u001b[0m", duration_ms: 3 },
      },
      tool_outputs: { call: "\u001b[32mfull output\u001b[0m\n" },
    },
    {
      id: "result",
      seq: 2,
      role: "tool",
      tool_call_id: "call",
      content: "\u001b[33mfallback\u001b[0m",
      created_at: "2026-01-01T00:00:00Z",
    },
    {
      id: "result2",
      seq: 3,
      role: "tool",
      tool_call_id: "fallback",
      content: "\u001b[33mfallback output\u001b[0m",
      created_at: "2026-01-01T00:00:00Z",
    },
  ])
  expect(messages[0]?.toolCalls[0]).toMatchObject({
    summary: "$ echo hi",
    output: "full output\n",
    error: "failed",
    status: "error",
  })
  expect(messages[0]?.toolCalls[1]).toMatchObject({
    summary: "src/app.py",
    output: "fallback output",
    status: "ok",
  })
})
