import { expect, test } from "bun:test"
import { ACTOR_TRACE_LIMIT, actorText, childTrace } from "../src/actorActivity"
import { tableNeedsStack, wrapMessageCells } from "../src/ui/messageLayout"

test("long table cells have no four-line display cap", () => {
  const text = Array.from({ length: 35 }, (_, i) => `word${i}`).join(" ")
  const lines = wrapMessageCells(text, 12)
  expect(lines.length).toBeGreaterThan(4)
  expect(lines.join(" ")).toBe(text)
  expect(lines.every((line) => Bun.stringWidth(line) <= 12)).toBe(true)
})

test("wide glyphs and unbroken words wrap without data loss", () => {
  const word = "日本語🙂abcdefghi"
  const lines = wrapMessageCells(word, 5)
  expect(lines.join("")).toBe(word)
  expect(lines.every((line) => Bun.stringWidth(line) <= 5)).toBe(true)
  expect(tableNeedsStack(3, 20)).toBe(true)
  expect(tableNeedsStack(3, 80)).toBe(false)
})

test("actor trace reflects streamed tool actions and text", () => {
  let trace = childTrace("", "subagent.start", { description: "Inspect" })
  trace = childTrace(trace, "tool.start", { name: "read_file", arguments_summary: "README.md" })
  trace = childTrace(trace, "tool.end", {
    name: "read_file",
    status: "ok",
    output_summary: "Evidence",
  })
  trace = childTrace(trace, "message.delta", { text: "Partial " })
  trace = childTrace(trace, "message.delta", { text: "answer" })
  expect(trace).toContain("[tool] read_file README.md")
  expect(trace).toContain("Evidence")
  expect(trace).toContain("Partial answer")
  expect(childTrace(trace, "reasoning.delta", { text: "private" })).toBe(trace)
  expect(childTrace(trace, "subagent.end", { status: "error", error: "max_steps" })).toContain(
    "[error] max_steps",
  )
})

test("child trace records queued work ahead of start", () => {
  const queued = childTrace("", "subagent.queued", { description: "Audit core" })
  expect(queued).toBe("[queued] Audit core\n")
  const started = childTrace(queued, "subagent.start", { description: "Audit core" })
  expect(started).toBe("[queued] Audit core\n[start] Audit core\n")
  expect(childTrace(started, "subagent.queued", { description: "Audit core" })).toBe(
    "[queued] Audit core\n[start] Audit core\n[queued] Audit core\n",
  )
  const blank = childTrace("", "subagent.queued", {})
  expect(blank).toBe("[queued] Queued\n")
  expect(childTrace("", "subagent.queued", { description: "\x1b[31mAudit" })).toBe(
    "[queued] Audit\n",
  )
})

test("child trace formats JSON tool arguments and appends bounded progress", () => {
  const start = childTrace("", "subagent.start", { description: "Inspect parser" })
  expect(start).toContain("[start] Inspect parser")
  const JSON_args = JSON.stringify({
    subagent_type: "explore",
    description: "Inspect parser",
    prompt: "x".repeat(1_000),
  })
  let trace = childTrace(start, "tool.start", { name: "task", arguments_summary: JSON_args })
  expect(trace).toContain("[tool] task explore · Inspect parser")
  expect(trace).not.toContain('"prompt"')
  trace = childTrace(trace, "tool.progress", {
    tool_call_id: "call",
    chunk: `${"y".repeat(20_000)}last-chunk`,
  })
  expect(trace.length).toBeLessThanOrEqual(ACTOR_TRACE_LIMIT)
  expect(trace.endsWith("last-chunk")).toBe(true)
  expect(trace).toContain("[earlier activity omitted]")
})

test("actor trace is bounded and strips terminal escape sequences", () => {
  expect(actorText("\x1b[31mhello\x1b[0m")).toBe("hello")
  expect(actorText("\x1b]8;;https://x\x07link\x1b]8;;\x07")).toBe("link")
  expect(actorText("\x1b[1;31mred\x1b[0m\tok\nnext\r")).toBe("red\tok\nnext")
  expect(actorText(42)).toBe("")
  const trace = childTrace("", "message.delta", { text: `${"x".repeat(20_000)}last` })
  expect(trace.length).toBeLessThanOrEqual(ACTOR_TRACE_LIMIT)
  expect(trace.endsWith("last")).toBe(true)
  expect(trace).toContain("earlier activity omitted")
})
