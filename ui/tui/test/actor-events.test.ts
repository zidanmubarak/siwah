import { expect, test } from "bun:test"
import {
  type ActorEvent,
  applyActorEvent,
  normalizeActorEvents,
  pruneActorEvents,
  settleActorEvents,
} from "../src/actorEvents"

test("message deltas coalesce, reset clears, end marks done", () => {
  let events: ActorEvent[] = []
  events = applyActorEvent(events, "message.start", { message_id: "m1", role: "assistant" })
  events = applyActorEvent(events, "message.delta", { message_id: "m1", text: "old" })
  events = applyActorEvent(events, "message.reset", { message_id: "m1" })
  events = applyActorEvent(events, "message.delta", { message_id: "m1", text: "new" })
  events = applyActorEvent(events, "message.end", { message_id: "m1" })
  expect(events).toEqual([{ kind: "message", id: "m1", text: "new", done: true }])
})

test("tool and job events upsert by id with formatted summary and bounded output", () => {
  let events: ActorEvent[] = []
  events = applyActorEvent(events, "tool.start", {
    tool_call_id: "c1",
    name: "read_file",
    arguments_summary: '{"path":"src/state.ts"}',
  })
  expect(events[0]).toMatchObject({
    kind: "tool",
    id: "c1",
    name: "read_file",
    summary: "src/state.ts",
    status: "running",
  })
  events = applyActorEvent(events, "tool.progress", { tool_call_id: "c1", chunk: "x".repeat(5000) })
  events = applyActorEvent(events, "tool.end", {
    tool_call_id: "c1",
    name: "read_file",
    status: "ok",
    output: '{"ok":true}',
    duration_ms: 12,
  })
  expect(events).toHaveLength(1)
  expect(events[0]).toMatchObject({ kind: "tool", status: "ok", durationMs: 12 })
  expect((events[0] as Extract<ActorEvent, { kind: "tool" }>).output?.length).toBeLessThanOrEqual(
    4000,
  )
  events = applyActorEvent(events, "job.started", {
    tool_call_id: "shell",
    id: "j1",
    command: "pytest -q",
    status: "running",
    lines_read: 0,
  })
  events = applyActorEvent(events, "job.completed", {
    tool_call_id: "shell",
    id: "j1",
    status: "completed",
    lines_read: 3,
    returncode: 0,
    output_tail: "ok",
  })
  expect(events.find((event) => event.kind === "job")).toMatchObject({
    command: "pytest -q",
    status: "completed",
    lines: 3,
    exitCode: 0,
  })
})

test("snapshot normalization maps snake_case fields and sanitizes/bounds", () => {
  const events = normalizeActorEvents([
    { kind: "message", id: "m", text: "\u001b[31mreport\u001b[0m", done: true },
    {
      kind: "tool",
      id: "t",
      name: "grep",
      summary: "s",
      status: "ok",
      duration_ms: 7,
      output: "o".repeat(5000),
    },
    { kind: "job", id: "j", status: "completed", lines: 2, returncode: 0, output_tail: "tail" },
  ])
  expect(events[0]).toEqual({ kind: "message", id: "m", text: "report", done: true })
  expect(events[1]).toMatchObject({ kind: "tool", durationMs: 7 })
  expect((events[1] as Extract<ActorEvent, { kind: "tool" }>).output?.length).toBe(4000)
  expect(events[2]).toMatchObject({ kind: "job", exitCode: 0, outputTail: "tail" })
})

test("pruning keeps latest message and running work", () => {
  const events: ActorEvent[] = [
    { kind: "message", id: "m0", text: "latest", done: true },
    ...Array.from({ length: 100 }, (_, i) => ({
      kind: "tool" as const,
      id: `t${i}`,
      name: "grep",
      summary: String(i),
      status: i === 99 ? ("running" as const) : ("ok" as const),
    })),
  ]
  const pruned = pruneActorEvents(events)
  expect(pruned.length).toBeLessThanOrEqual(80)
  expect(pruned.some((event) => event.kind === "message" && event.id === "m0")).toBe(true)
  expect(pruned.some((event) => event.kind === "tool" && event.id === "t99")).toBe(true)
})

test("pruning keeps all messages ahead of old tool events", () => {
  const events: ActorEvent[] = [
    ...["m0", "m1", "m2", "m3"].map(
      (id): ActorEvent => ({ kind: "message", id, text: `report ${id}`, done: true }),
    ),
    ...Array.from({ length: 100 }, (_, i) => ({
      kind: "tool" as const,
      id: `t${i}`,
      name: "grep",
      summary: String(i),
      status: i === 99 ? ("running" as const) : ("ok" as const),
    })),
  ]
  const pruned = pruneActorEvents(events)
  expect(pruned.length).toBeLessThanOrEqual(80)
  expect(pruned.filter((event) => event.kind === "message").map((event) => event.id)).toEqual([
    "m0",
    "m1",
    "m2",
    "m3",
  ])
  expect(pruned.some((event) => event.kind === "tool" && event.id === "t99")).toBe(true)
  expect(pruned.some((event) => event.kind === "tool" && event.id === "t0")).toBe(false)
})

test("pruning keeps active running work before many messages", () => {
  const events: ActorEvent[] = [
    {
      kind: "tool",
      id: "active",
      name: "bash",
      summary: "pytest",
      status: "running",
    },
    ...Array.from({ length: 80 }, (_, index) => ({
      kind: "message" as const,
      id: `m${index}`,
      text: `report ${index}`,
      done: false,
    })),
  ]
  const pruned = pruneActorEvents(events)
  expect(pruned.length).toBeLessThanOrEqual(80)
  expect(
    pruned.some(
      (event) => event.kind === "tool" && event.id === "active" && event.status === "running",
    ),
  ).toBe(true)
  expect(pruned.some((event) => event.kind === "message" && event.id === "m79")).toBe(true)
})

test("pruning keeps the newest messages when messages alone exceed the cap", () => {
  const events: ActorEvent[] = Array.from({ length: 85 }, (_, i) => ({
    kind: "message",
    id: `m${i}`,
    text: String(i),
    done: true,
  }))
  const pruned = pruneActorEvents(events)
  expect(pruned.length).toBeLessThanOrEqual(80)
  const messageIds = pruned.filter((event) => event.kind === "message").map((event) => event.id)
  expect(messageIds.at(-1)).toBe("m84")
  expect(messageIds).not.toContain("m0")
})

test("unknown event types leave the actor timeline unchanged", () => {
  const events: ActorEvent[] = [{ kind: "notice", tone: "info", text: "keep" }]
  expect(applyActorEvent(events, "unknown.event", { anything: true })).toEqual(events)
})

test("diff, notices, and attribution events append bounded structured entries", () => {
  let events: ActorEvent[] = []
  events = applyActorEvent(events, "diff", { path: "src/a.ts", patch: "x".repeat(15_000) })
  events = applyActorEvent(events, "error", { code: "provider_error", message: "boom" })
  events = applyActorEvent(events, "budget.extended", { new_limit: 100 })
  events = applyActorEvent(events, "permission.request", {
    tool: "bash",
    preview: "Run tests",
  })
  events = applyActorEvent(events, "permission.resolved", { decision: "once", reason: "ok" })
  events = applyActorEvent(events, "question.request", { header: "Confirm", question: "Proceed?" })
  events = applyActorEvent(events, "question.resolved", { reason: "answered" })
  expect(events[0]).toMatchObject({ kind: "diff", path: "src/a.ts" })
  expect((events[0] as Extract<ActorEvent, { kind: "diff" }>).patch).toHaveLength(12_000)
  expect(events[1]).toEqual({ kind: "notice", tone: "error", text: "boom" })
  expect(events[2]).toEqual({
    kind: "notice",
    tone: "warning",
    text: "Budget extended to 100 steps",
  })
  expect(events[3]).toEqual({
    kind: "notice",
    tone: "warning",
    text: "Permission requested: bash · Run tests",
  })
  expect(events[4]).toEqual({
    kind: "notice",
    tone: "info",
    text: "Permission resolved · once · ok",
  })
  expect(events[5]).toEqual({
    kind: "notice",
    tone: "warning",
    text: "Question requested: Confirm · Proceed?",
  })
  expect(events[6]).toEqual({ kind: "notice", tone: "info", text: "Question resolved · answered" })
  expect(events).toHaveLength(7)
})

test("terminal status settles open messages and active tool/job entries", () => {
  const events: ActorEvent[] = [
    { kind: "message", id: "m1", text: "partial", done: false },
    { kind: "message", id: "m2", text: "done", done: true },
    { kind: "tool", id: "t1", name: "bash", summary: "pytest", status: "running" },
    { kind: "tool", id: "t2", name: "read_file", summary: "a", status: "ok" },
    { kind: "job", id: "j1", status: "running", lines: 2 },
    { kind: "job", id: "j2", status: "completed", lines: 4 },
  ]
  const cancelled = settleActorEvents(events, "cancelled")
  expect(cancelled[0]).toEqual({ kind: "message", id: "m1", text: "partial", done: true })
  expect(cancelled[1]).toEqual({ kind: "message", id: "m2", text: "done", done: true })
  expect(cancelled[2]).toMatchObject({ kind: "tool", status: "cancelled" })
  expect(cancelled[3]).toMatchObject({ kind: "tool", status: "ok" })
  expect(cancelled[4]).toMatchObject({ kind: "job", status: "cancelled" })
  expect(cancelled[5]).toMatchObject({ kind: "job", status: "completed" })

  const errored = settleActorEvents(events, "error")
  expect(errored[0]).toMatchObject({ kind: "message", done: true })
  expect(errored[2]).toMatchObject({ kind: "tool", status: "error" })
  expect(errored[4]).toMatchObject({ kind: "job", status: "failed" })

  const completed = settleActorEvents(events, "completed")
  expect(completed[2]).toMatchObject({ kind: "tool", status: "ok" })
  expect(completed[4]).toMatchObject({ kind: "job", status: "completed" })
})

test("normalization ignores malformed entries and accepts camelCase fields", () => {
  const events = normalizeActorEvents([
    null,
    { kind: "unknown" },
    { kind: "message", id: "m", text: "hi" },
    {
      kind: "tool",
      id: "t",
      name: "read_file",
      summary: '{"path":"README.md"}',
      status: "ok",
      durationMs: 4,
      edited: true,
    },
    { kind: "job", id: "j", status: "running", lines: 1, exitCode: null, outputTail: "t" },
    { kind: "diff", path: "p", patch: "q" },
    { kind: "notice", tone: "warning", text: "n" },
  ])
  expect(events).toEqual([
    { kind: "message", id: "m", text: "hi", done: false },
    {
      kind: "tool",
      id: "t",
      name: "read_file",
      summary: "README.md",
      status: "ok",
      durationMs: 4,
      edited: true,
    },
    { kind: "job", id: "j", status: "running", lines: 1, exitCode: null, outputTail: "t" },
    { kind: "diff", path: "p", patch: "q" },
    { kind: "notice", tone: "warning", text: "n" },
  ])
})
