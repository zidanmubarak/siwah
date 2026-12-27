import { expect, test } from "bun:test"
import type { EventEnvelope, Session } from "../src/api/client"
import { backgroundWorkSummary } from "../src/backgroundActivity"
import { type BackgroundActor, type ToolView, TuiStore, type UiMessage } from "../src/state"

function message(tools: ToolView[]): UiMessage {
  return {
    id: "answer",
    role: "assistant",
    content: "",
    reasoning: "",
    streaming: false,
    createdAt: "2026-01-01T00:00:00Z",
    toolCalls: tools,
    diffs: [],
    reasoningOpen: false,
  }
}

function tool(overrides: Partial<ToolView> = {}): ToolView {
  return {
    id: "tool",
    name: "bash",
    summary: "npm test",
    status: "ok",
    output: "",
    error: null,
    durationMs: null,
    ...overrides,
  }
}

function actor(overrides: Partial<BackgroundActor> = {}): BackgroundActor {
  return {
    id: "actor",
    startSeq: 1,
    name: "explore",
    description: "Inspect parser",
    status: "running",
    activity: "read_file",
    ...overrides,
  }
}

const session: Session = {
  id: "ses_activity",
  cwd: "D:/fixture",
  title: "Background activity",
  model: "mock/model",
  mode: "build",
  status: "idle",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  metadata: {},
  last_event_seq: 0,
}

type Internals = {
  handleEvent: (event: Partial<EventEnvelope>) => void
  startStream: (sessionId: string) => void
}

function ready() {
  const store = new TuiStore()
  store.session(session)
  ;(store as unknown as Internals).startStream = () => {}
  return store
}

function event(store: TuiStore, seq: number, type: string, data: Record<string, unknown>) {
  ;(store as unknown as Internals).handleEvent({
    seq,
    id: `activity-event-${seq}`,
    session_id: session.id,
    type,
    data,
  })
}

test("background work summary counts running jobs and children under ok tools", () => {
  const summary = backgroundWorkSummary(
    [
      message([
        tool({
          id: "shell",
          name: "bash",
          status: "ok",
          backgroundJob: {
            id: "job",
            seq: 2,
            status: "running",
            lines: 2,
            exitCode: null,
          },
        }),
        tool({
          id: "delegate",
          name: "task",
          summary: "Inspect",
          status: "ok",
          children: [
            {
              id: "child",
              seq: 3,
              startSeq: 3,
              name: "explore",
              description: "Inspect parser",
              status: "running",
              activity: "read_file",
            },
          ],
        }),
      ]),
    ],
    [],
  )
  expect(summary?.count).toBe(2)
  expect(summary?.label).toContain("2 background tasks")
  expect(summary?.label).toContain("explore · Inspect parser · read_file")
})

test("background work summary ignores finished work and includes running actors", () => {
  expect(
    backgroundWorkSummary(
      [
        message([
          tool({
            id: "shell",
            status: "ok",
            backgroundJob: { id: "job", seq: 2, status: "completed", lines: 4, exitCode: 0 },
          }),
          tool({
            id: "delegate",
            status: "ok",
            children: [
              {
                id: "child",
                seq: 1,
                startSeq: 1,
                name: "explore",
                status: "completed",
                activity: "Done",
              },
            ],
          }),
        ]),
      ],
      [actor({ id: "done", status: "completed" })],
    ),
  ).toBeNull()

  const summary = backgroundWorkSummary(
    [message([tool({ id: "delegate", status: "running", children: [] })])],
    [
      actor({ id: "old", startSeq: 1, name: "review", description: "Review diff" }),
      actor({ id: "latest", startSeq: 5, name: "explore", description: "Inspect parser" }),
    ],
  )
  expect(summary?.count).toBe(2)
  expect(summary?.label).toContain("2 background tasks")
  expect(summary?.label).toContain("explore · Inspect parser · read_file")
})

test("completed run.end keeps background jobs and children visible while idle", () => {
  const store = ready()
  event(store, 1, "message.start", { message_id: "m", role: "assistant" })
  event(store, 2, "tool.start", { message_id: "m", tool_call_id: "delegate", name: "task" })
  event(store, 3, "subagent.start", {
    task_call_id: "delegate",
    session_id: "child",
    subagent: "explore",
    description: "Inspect parser",
  })
  event(store, 4, "tool.end", {
    message_id: "m",
    tool_call_id: "delegate",
    status: "ok",
    output: "started",
  })
  event(store, 5, "tool.start", { message_id: "m", tool_call_id: "shell", name: "bash" })
  event(store, 6, "job.started", {
    tool_call_id: "shell",
    id: "job",
    status: "running",
    lines_read: 1,
  })
  event(store, 7, "tool.end", {
    message_id: "m",
    tool_call_id: "shell",
    status: "ok",
    output: "started job",
  })
  event(store, 8, "run.end", { reason: "completed" })
  expect(store.running()).toBe(false)
  const summary = backgroundWorkSummary(store.messages(), store.backgroundActors())
  expect(summary?.count).toBe(2)
  expect(summary?.label).toContain("2 background tasks")
})

test("cancelled runs settle background work while completed siblings remain visible", () => {
  const store = ready()
  event(store, 1, "message.start", { message_id: "m", role: "assistant" })
  event(store, 2, "tool.start", { message_id: "m", tool_call_id: "delegate", name: "task" })
  event(store, 3, "subagent.start", {
    task_call_id: "delegate",
    session_id: "done-child",
    subagent: "explore",
    description: "Finished child",
  })
  event(store, 4, "subagent.end", {
    task_call_id: "delegate",
    session_id: "done-child",
    status: "completed",
  })
  event(store, 5, "subagent.start", {
    task_call_id: "delegate",
    session_id: "running-child",
    subagent: "review",
    description: "Running child",
  })
  event(store, 6, "tool.start", { message_id: "m", tool_call_id: "shell", name: "bash" })
  event(store, 7, "job.started", {
    tool_call_id: "shell",
    id: "job",
    status: "running",
    lines_read: 1,
  })
  event(store, 8, "cancelled", {})
  expect(store.running()).toBe(false)
  const tools = store.messages()[0]?.toolCalls ?? []
  const children = tools.find((tool) => tool.id === "delegate")?.children ?? []
  expect(children.find((child) => child.id === "done-child")?.status).toBe("completed")
  expect(children.find((child) => child.id === "running-child")?.status).toBe("cancelled")
  expect(tools.find((tool) => tool.id === "shell")?.backgroundJob?.status).toBe("cancelled")
  const summary = backgroundWorkSummary(store.messages(), store.backgroundActors())
  expect(summary).toBeNull()
})

test("background job events carry command and accept snapshot replacement", () => {
  const store = ready()
  event(store, 1, "message.start", { message_id: "m", role: "assistant" })
  event(store, 2, "tool.start", { message_id: "m", tool_call_id: "shell", name: "bash" })
  event(store, 3, "job.started", {
    tool_call_id: "shell",
    id: "job",
    command: "pytest -q",
    status: "running",
    lines_read: 0,
  })
  const job = () => store.messages()[0]?.toolCalls[0]?.backgroundJob
  expect(job()).toMatchObject({ command: "pytest -q", status: "running" })
  expect(job()?.events).toEqual([
    { kind: "job", id: "job", status: "running", command: "pytest -q", lines: 0 },
  ])
  event(store, 4, "job.progress", {
    tool_call_id: "shell",
    id: "job",
    status: "running",
    lines_read: 2,
    output_tail: "running",
  })
  expect(job()).toMatchObject({ command: "pytest -q", lines: 2, outputTail: "running" })
  expect(job()?.events?.[0]).toMatchObject({
    kind: "job",
    id: "job",
    status: "running",
    command: "pytest -q",
    lines: 2,
  })
  event(store, 5, "job.completed", {
    tool_call_id: "shell",
    id: "job",
    status: "completed",
    lines_read: 3,
    returncode: 0,
    output_tail: "ok",
    command: "pytest -q",
    events: [{ kind: "notice", tone: "info", text: "snapshot job" }],
  })
  expect(job()?.events).toEqual([{ kind: "notice", tone: "info", text: "snapshot job" }])
  expect(job()).toMatchObject({
    command: "pytest -q",
    status: "completed",
    lines: 3,
    exitCode: 0,
    outputTail: "ok",
  })
  event(store, 6, "job.completed", {
    tool_call_id: "shell",
    id: "job",
    status: "completed",
    lines_read: 4,
    events: [{ kind: "job", id: "job", status: "completed", lines: 4 }],
  })
  expect(job()?.events).toEqual([{ kind: "job", id: "job", status: "completed", lines: 4 }])
  expect(job()?.command).toBe("pytest -q")
})
