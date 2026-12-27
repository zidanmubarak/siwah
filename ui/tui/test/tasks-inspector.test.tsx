import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import type { ChatMessage, EventEnvelope, Session, TaskOutput, TaskView } from "../src/api/client"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"

type Internals = {
  api: unknown
  startStream: (id: string) => void
  handleEvent: (event: Partial<EventEnvelope>) => void
}

function session(id: string): Session {
  return {
    id,
    cwd: "D:/fixture",
    model: "mock/model",
    mode: "build",
    title: id,
    status: "idle",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    metadata: {},
    last_event_seq: 0,
  }
}

function chat(
  overrides: Partial<ChatMessage> & Pick<ChatMessage, "id" | "seq" | "role">,
): ChatMessage {
  return {
    content: "",
    reasoning: "",
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  }
}

function task(overrides: Partial<TaskView> = {}): TaskView {
  return {
    id: "task_agent_scan",
    type: "agent",
    parent_session_id: "ses_main",
    child_session_id: "ses_child",
    originating_tool_call_id: "call_1",
    title: "Scan repo",
    description: "Look for issues",
    status: "running",
    progress_message: "Reading src/app.ts",
    created_at: "2026-01-01T00:00:00Z",
    started_at: "2026-01-01T00:00:01Z",
    updated_at: "2026-01-01T00:00:02Z",
    completed_at: null,
    output_reference: { kind: "session", id: "ses_child" },
    output_preview: "preview line one\npreview line two",
    error: null,
    cancel_supported: true,
    metadata: {},
    ...overrides,
  }
}

function output(overrides: Partial<TaskOutput> = {}): TaskOutput {
  return {
    task_id: "task_agent_scan",
    kind: "session",
    available: true,
    text: "",
    offset: 0,
    bytes: 0,
    truncated: false,
    complete: true,
    preview: null,
    child_session_id: null,
    output_reference: {},
    ...overrides,
  }
}

function ready(apiOverrides: Record<string, unknown> = {}) {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  ;(store as unknown as Internals).api = {
    session: async (id: string) => session(id),
    messages: async () => ({ messages: [] }),
    tasks: async () => ({ tasks: [] }),
    ...apiOverrides,
  }
  ;(store as unknown as Internals).startStream = () => {}
  store.session(session("ses_main"))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

async function settle(ui: Awaited<ReturnType<typeof testRender>>) {
  for (let index = 0; index < 3; index += 1) {
    await Promise.resolve()
    await ui.renderOnce()
  }
}

test("tasks inspector lists tasks, shows details, opens output and transcript", async () => {
  const outputRequests: Array<[string, number, number]> = []
  const transcriptCalls: string[] = []
  const transcript = [
    chat({ id: "t1", seq: 1, role: "user", content: "Inspect child" }),
    chat({ id: "t2", seq: 2, role: "assistant", content: "CHILD_TRANSCRIPT_DETAIL" }),
  ]
  const agent = task()
  const shell = task({
    id: "task_shell_job1",
    type: "shell",
    title: "pytest -q",
    description: "pytest -q",
    status: "completed",
    progress_message: "done",
    child_session_id: null,
    originating_tool_call_id: "call_2",
    cancel_supported: false,
    output_reference: { kind: "file", id: "task_shell_job1", bytes: 120 },
    output_preview: "3 passed",
    completed_at: "2026-01-01T00:00:09Z",
    started_at: "2026-01-01T00:00:05Z",
    updated_at: "2026-01-01T00:00:09Z",
    created_at: "2026-01-01T00:00:04Z",
  })
  const store = ready({
    tasks: async () => ({ tasks: [agent, shell] }),
    taskOutput: async (_sid: string, tid: string, offset: number, limit: number) => {
      outputRequests.push([tid, offset, limit])
      return output({
        task_id: tid,
        text: "output line A\noutput line B",
        bytes: 29,
        child_session_id: "ses_child",
        output_reference: { kind: "session", id: "ses_child" },
      })
    },
    messages: async (id: string) => {
      transcriptCalls.push(id)
      return { messages: transcript }
    },
  })
  await store.reloadTasks()
  store.openDialog({ type: "tasks" })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 40,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    expect(frame).toContain("task inspector")
    expect(frame).toContain("agent · Scan repo")
    expect(frame).toContain("task_agent_scan · agent · running · Reading src/app.ts")
    expect(frame).toContain("Look for issues")
    expect(frame).toContain("tool call: call_1")
    expect(frame).toContain("output preview")
    expect(frame).toContain("preview line two")
    expect(frame).toContain("transcript: ses_child · t to open")
    expect(frame).toContain("c stops this task")

    ui.mockInput.pressArrow("down")
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("task_shell_job1 · shell · completed")
    expect(frame).toContain("Task finished.")
    expect(frame).toContain("output: file · 120 bytes")
    expect(frame).toContain("3 passed")

    ui.mockInput.pressArrow("up")
    await settle(ui)
    ui.mockInput.pressEnter()
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("task output")
    expect(frame).toContain("task_agent_scan · running · session · 29 bytes")
    expect(frame).toContain("output line A")
    expect(frame).toContain("output line B")
    expect(outputRequests).toEqual([["task_agent_scan", 0, 200_000]])

    ui.mockInput.pressEscape()
    await Bun.sleep(20)
    await settle(ui)
    expect(ui.captureCharFrame()).toContain("task inspector")
    ui.mockInput.pressKey("t")
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("CHILD_TRANSCRIPT_DETAIL")
    expect(transcriptCalls).toEqual(["ses_child"])
    expect(store.dialog()?.type).toBe("actor-transcript")
    expect(store.session()?.id).toBe("ses_main")
  } finally {
    await ui.dispose()
  }
})

test("task output view pages long output instead of silently truncating", async () => {
  const requests: Array<[number, number]> = []
  const firstText = "first chunk line"
  const secondText = "\nlast chunk line"
  const store = ready({
    tasks: async () => ({
      tasks: [
        task({
          output_reference: { kind: "file", id: "task_agent_scan", bytes: 60, truncated: true },
        }),
      ],
    }),
    taskOutput: async (_sid: string, tid: string, offset: number, limit: number) => {
      requests.push([offset, limit])
      const complete = offset > 0
      return output({
        task_id: tid,
        kind: "file",
        text: complete ? secondText : firstText,
        offset,
        bytes: 60,
        truncated: true,
        complete,
        output_reference: { kind: "file", id: tid, bytes: 60, truncated: true },
      })
    },
  })
  await store.reloadTasks()
  store.openDialog({ type: "tasks" })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 40,
  })
  try {
    await settle(ui)
    ui.mockInput.pressEnter()
    await settle(ui)
    let frame = ui.captureCharFrame()
    expect(frame).toContain("first chunk line")
    expect(frame).toContain("· truncated")
    expect(frame).toContain("m load more")
    expect(requests).toEqual([[0, 200_000]])

    ui.mockInput.pressKey("m")
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("first chunk line")
    expect(frame).toContain("last chunk line")
    expect(frame).not.toContain("m load more")
    expect(requests).toEqual([
      [0, 200_000],
      [firstText.length, 200_000],
    ])
    expect(store.tasks()[0]?.status).toBe("running")
  } finally {
    await ui.dispose()
  }
})

test("task output view falls back to the stored preview when output is unavailable", async () => {
  const store = ready({
    tasks: async () => ({
      tasks: [
        task({
          status: "completed",
          output_reference: { kind: "file", id: "task_agent_scan", bytes: 0 },
          output_preview: "preview only text",
        }),
      ],
    }),
    taskOutput: async (_sid: string, tid: string) =>
      output({
        task_id: tid,
        kind: "file",
        available: false,
        preview: "preview only text",
      }),
  })
  await store.reloadTasks()
  store.openDialog({ type: "tasks" })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 40,
  })
  try {
    await settle(ui)
    ui.mockInput.pressEnter()
    await settle(ui)
    const frame = ui.captureCharFrame()
    expect(frame).toContain("preview only text")
    expect(frame).not.toContain("No output has been captured")
  } finally {
    await ui.dispose()
  }
})

test("stopping a task updates only after the daemon confirms", async () => {
  const held: { resolve?: (value: TaskView) => void } = {}
  let cancelCalls = 0
  const running = task()
  const cancelled = task({
    status: "cancelled",
    completed_at: "2026-01-01T00:00:10Z",
    updated_at: "2026-01-01T00:00:10Z",
    error: "Stopped",
  })
  const store = ready({
    tasks: async () => ({ tasks: [running] }),
    cancelTask: async () => {
      cancelCalls += 1
      return await new Promise<TaskView>((resolve) => {
        held.resolve = resolve
      })
    },
  })
  await store.reloadTasks()
  store.openDialog({ type: "tasks" })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 40,
  })
  try {
    await settle(ui)
    ui.mockInput.pressKey("c")
    await settle(ui)
    expect(cancelCalls).toBe(1)
    expect(store.tasks()[0]?.status).toBe("running")
    let frame = ui.captureCharFrame()
    expect(frame).toContain("stopping task_agent_scan")
    expect(frame).toContain("task_agent_scan · agent · running")

    held.resolve?.(cancelled)
    await settle(ui)
    expect(store.tasks()[0]?.status).toBe("cancelled")
    frame = ui.captureCharFrame()
    expect(frame).toContain("task_agent_scan · agent · cancelled")
    expect(frame).toContain("Task finished.")
    expect(frame).not.toContain("stopping task_agent_scan")
  } finally {
    await ui.dispose()
  }
})

test("failed stop request keeps the task running and reloads from the daemon", async () => {
  let listCalls = 0
  let cancelCalls = 0
  const store = ready({
    tasks: async () => {
      listCalls += 1
      return { tasks: [task()] }
    },
    cancelTask: async () => {
      cancelCalls += 1
      throw new Error("Task task_agent_scan is no longer active")
    },
  })
  await store.reloadTasks()
  store.openDialog({ type: "tasks" })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 40,
  })
  try {
    await settle(ui)
    expect(listCalls).toBe(1)
    ui.mockInput.pressKey("c")
    await settle(ui)
    expect(cancelCalls).toBe(1)
    expect(listCalls).toBe(2)
    expect(store.tasks()[0]?.status).toBe("running")
    const frame = ui.captureCharFrame()
    expect(frame).toContain("task_agent_scan · agent · running")
    expect(frame).not.toContain("stopping task_agent_scan")
  } finally {
    await ui.dispose()
  }
})

test("task events are ordered, idempotent, and terminal states are immutable", () => {
  const store = new TuiStore()
  store.session(session("ses_main"))
  const internals = store as unknown as Internals
  let seq = 0
  const emit = (type: string, data: Record<string, unknown>) => {
    seq += 1
    internals.handleEvent({
      seq,
      id: `task-event-${seq}`,
      session_id: "ses_main",
      type: type as EventEnvelope["type"],
      data,
    })
  }

  emit("task.created", {
    id: "task_agent_x",
    type: "agent",
    status: "pending",
    title: "Scan repo",
    parent_session_id: "ses_main",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    cancel_supported: true,
  })
  expect(store.tasks().map((item) => item.id)).toEqual(["task_agent_x"])
  expect(store.tasks()[0]?.status).toBe("pending")
  expect(store.tasks()[0]?.cancel_supported).toBe(true)

  emit("task.started", {
    id: "task_agent_x",
    status: "running",
    started_at: "2026-01-01T00:00:01Z",
    updated_at: "2026-01-01T00:00:01Z",
    progress_message: "Reading",
  })
  expect(store.tasks()[0]?.status).toBe("running")
  expect(store.tasks()[0]?.progress_message).toBe("Reading")

  emit("task.progress", {
    id: "task_agent_x",
    status: "running",
    updated_at: "2025-12-31T23:59:59Z",
    progress_message: "stale",
  })
  expect(store.tasks()[0]?.progress_message).toBe("Reading")

  emit("task.progress", {
    id: "task_agent_x",
    status: "running",
    updated_at: "2026-01-01T00:00:01Z",
    progress_message: "Reading",
  })
  expect(store.tasks()).toHaveLength(1)
  expect(store.tasks()[0]?.progress_message).toBe("Reading")

  emit("task.progress", {
    id: "task_agent_x",
    status: "running",
    updated_at: "2026-01-01T00:00:02Z",
    progress_message: "[31mRunning tests[0m",
  })
  expect(store.tasks()[0]?.progress_message).toBe("Running tests")
  expect(store.tasks()[0]?.progress_message).not.toContain("")

  emit("task.completed", {
    id: "task_agent_x",
    status: "completed",
    updated_at: "2026-01-01T00:00:03Z",
    completed_at: "2026-01-01T00:00:03Z",
    output_preview: "done",
  })
  expect(store.tasks()[0]?.status).toBe("completed")
  expect(store.tasks()[0]?.output_preview).toBe("done")

  emit("task.progress", {
    id: "task_agent_x",
    status: "running",
    updated_at: "2026-01-01T00:00:09Z",
    progress_message: "late",
  })
  emit("task.failed", {
    id: "task_agent_x",
    status: "failed",
    updated_at: "2026-01-01T00:00:10Z",
    error: "late failure",
  })
  emit("task.cancelled", {
    id: "task_agent_x",
    status: "cancelled",
    updated_at: "2026-01-01T00:00:11Z",
  })
  expect(store.tasks()[0]?.status).toBe("completed")
  expect(store.tasks()[0]?.progress_message).toBe("Running tests")
  expect(store.tasks()[0]?.error).toBeNull()

  emit("task.created", { status: "running" })
  emit("task.progress", {
    id: "task_bad",
    status: "bogus",
    updated_at: "2026-01-01T00:00:12Z",
  })
  expect(store.tasks()).toHaveLength(1)

  emit("task.created", {
    id: "task_shell_y",
    type: "shell",
    status: "pending",
    title: "pytest -q",
    parent_session_id: "ses_main",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  })
  expect(store.tasks().map((item) => item.id)).toEqual(["task_shell_y", "task_agent_x"])
  expect(store.tasks()[0]?.type).toBe("shell")
  expect(store.tasks()[0]?.title).toBe("pytest -q")
})
