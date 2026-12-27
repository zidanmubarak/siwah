import { expect, test } from "bun:test"
import type { BoxRenderable } from "@opentui/core"
import { testRender } from "@opentui/solid"
import { TuiStore, type UiMessage } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { ToolCard } from "../src/ui/ToolCard"

function readyStore() {
  const store = new TuiStore()
  store.theme(resolveTheme("siwah-dark", false))
  store.models({ providers: [], roles: { main: "mock/model-a" } })
  store.auth({ providers: [] })
  store.connection("online")
  store.session({
    id: "bugfix",
    title: "Benchmark fixes",
    cwd: "D:/work/siwah",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

const answer = (overrides: Partial<UiMessage> = {}): UiMessage => ({
  id: "answer",
  role: "assistant",
  content: "The requested answer.",
  reasoning: "",
  streaming: false,
  createdAt: "",
  toolCalls: [],
  diffs: [],
  reasoningOpen: false,
  ...overrides,
})

const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 20))

function internal(store: TuiStore) {
  return store as unknown as {
    handleEvent: (event: Record<string, unknown>) => void
  }
}

test("an unfinished run leaves a durable transcript notice after toasts disappear", async () => {
  const store = readyStore()
  store.messages([answer({ content: "", streaming: true })])
  store.running(true)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const message = "No tool call succeeded for 3 consecutive steps; stopping."
    internal(store).handleEvent({
      seq: 10,
      type: "error",
      data: { code: "stalled", message, retryable: false },
    })
    internal(store).handleEvent({ seq: 11, type: "run.end", data: { reason: "stalled" } })
    // Simulate the short-lived toast expiring; the transcript notice remains.
    store.toasts([])
    await setup.renderOnce()
    expect(store.running()).toBe(false)
    expect(setup.captureCharFrame()).toContain("Run failed")
    expect(setup.captureCharFrame()).toContain(message)
    expect(setup.captureCharFrame()).not.toContain("working ·")
  } finally {
    setup.renderer.destroy()
  }
})

test("a run ending at the step limit explains itself without an error event", async () => {
  const store = readyStore()
  store.messages([answer({ content: "Partial answer" })])
  store.running(true)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    internal(store).handleEvent({ seq: 4, type: "run.end", data: { reason: "max_steps" } })
    await setup.renderOnce()
    expect(store.runNotice()?.title).toBe("Step limit reached")
    expect(setup.captureCharFrame()).toContain("Step limit reached")
    expect(setup.captureCharFrame()).toContain("step limit was reached")
  } finally {
    setup.renderer.destroy()
  }
})

test("a completed run does not add a warning", async () => {
  const store = readyStore()
  store.messages([answer({ content: "Done" })])
  store.running(true)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 24,
  })
  try {
    await setup.renderOnce()
    internal(store).handleEvent({ seq: 4, type: "run.end", data: { reason: "completed" } })
    await setup.renderOnce()
    expect(store.runNotice()).toBeNull()
    expect(setup.captureCharFrame()).not.toContain("Run ended early")
  } finally {
    setup.renderer.destroy()
  }
})

test("provider backoff is visible in the activity line and clears on stream start", async () => {
  const store = readyStore()
  store.messages([answer({ content: "" })])
  store.running(true)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 24,
  })
  try {
    await setup.renderOnce()
    internal(store).handleEvent({
      seq: 2,
      type: "provider.retry",
      data: {
        attempt: 1,
        max_attempts: 3,
        delay_s: 1.2,
        model: "model-a",
        code: "provider_rate_limited",
        message: "rate limited",
      },
    })
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("retrying in 1.2s")
    expect(frame).toContain("attempt 1/3")
    expect(frame).toContain("provider rate limited")
    internal(store).handleEvent({
      seq: 3,
      type: "message.start",
      data: { role: "assistant", message_id: "answer" },
    })
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("retrying in")
  } finally {
    setup.renderer.destroy()
  }
})

test("unlimited reconnect shows the attempt without a denominator", async () => {
  const store = readyStore()
  store.running(true)
  store.providerRetry({
    delayMs: 2000,
    attempt: 4,
    max: 0,
    model: "mock/model-a",
    code: "provider_transport",
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("attempt 4")
    expect(frame).not.toContain("attempt 4/0")
  } finally {
    setup.renderer.destroy()
  }
})

test("completed task flow hides itself and long transcripts load earlier pages", async () => {
  const done = readyStore()
  done.todos([
    { id: "1", content: "Inspect project", status: "done" },
    { id: "2", content: "Run checks", status: "done" },
  ])
  done.messages([answer({ content: "All done" })])
  const doneSetup = await testRender(() => <App store={done} initialize={false} />, {
    width: 100,
    height: 26,
  })
  try {
    await doneSetup.renderOnce()
    expect(doneSetup.renderer.root.findDescendantById("todo-panel")).toBeUndefined()
    expect(doneSetup.captureCharFrame()).not.toContain("tasks 2/2")
  } finally {
    doneSetup.renderer.destroy()
  }

  const store = readyStore()
  store.messages(
    Array.from({ length: 240 }, (_, index) =>
      answer({ id: `m${index}`, content: `entry ${index}` }),
    ),
  )
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 28,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("earlier messages")
    expect(setup.captureCharFrame()).toContain("entry 239")
    const earlier = setup.renderer.root.findDescendantById("transcript-earlier")
    if (!earlier) throw new Error("Earlier messages control is missing")
    await setup.mockMouse.click(earlier.x + 1, earlier.y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("earlier messages")
  } finally {
    setup.renderer.destroy()
  }
})

test("task flow keeps one dock row and expands to task rows", async () => {
  const store = readyStore()
  store.todos(
    Array.from({ length: 10 }, (_, index) => ({
      id: `task-${index + 1}`,
      content: `G${index + 1}: PASS [${index + 12}/${index + 12}]`,
      status: index < 8 ? "done" : "in_progress",
    })),
  )
  store.messages([answer({ content: "Working" })])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 36,
  })
  try {
    await setup.renderOnce()
    const panel = setup.renderer.root.findDescendantById("todo-panel") as BoxRenderable | undefined
    const composer = setup.renderer.root.findDescendantById("composer-panel") as
      | BoxRenderable
      | undefined
    expect(panel).toBeDefined()
    expect(composer).toBeDefined()
    if (!panel || !composer) throw new Error("Task or composer panel is missing")
    expect(panel.x + panel.width).toBe(composer.x + composer.width)
    expect(panel.height).toBe(1)
    let frame = setup.captureCharFrame()
    expect(frame).toContain("tasks 8/10")
    expect(frame).toContain("G9: PASS")
    const toggle = setup.renderer.root.findDescendantById("task-flow-toggle")
    if (!toggle) throw new Error("Task flow toggle is missing")
    await setup.mockMouse.click(toggle.x + 1, toggle.y)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toContain("G1: PASS [12/12]")
    for (let index = 1; index <= 10; index += 1) {
      const row = setup.renderer.root.findDescendantById(`task-row-task-${index}`) as
        | BoxRenderable
        | undefined
      expect(row?.height).toBe(1)
    }
  } finally {
    setup.renderer.destroy()
  }
})

test("long task labels stay in the flow summary", async () => {
  const store = readyStore()
  const label = `检查 👨‍👩‍👧 ${"very-long-task ".repeat(8)}`
  store.todos([{ id: "long", content: label, status: "in_progress" }])
  store.messages([answer({ content: "Working" })])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const panel = setup.renderer.root.findDescendantById("todo-panel") as BoxRenderable | undefined
    expect(panel?.height).toBe(1)
    expect(setup.captureCharFrame()).toContain("检查 👨‍👩‍👧")
  } finally {
    setup.renderer.destroy()
  }
})

test("a long transcript shares one resize subscription", async () => {
  const store = readyStore()
  store.messages(
    Array.from({ length: 40 }, (_, index) =>
      answer({
        id: `m${index}`,
        content: `answer ${index}`,
        toolCalls: [
          {
            id: `tool-${index}`,
            name: index % 2 === 0 ? "read_file" : "bash",
            summary: index % 2 === 0 ? '{"path":"main.py"}' : '{"command":"echo hi"}',
            output: "line",
            status: "ok",
            durationMs: 1,
            error: null,
          },
        ],
      }),
    ),
  )
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const renderer = setup.renderer as unknown as { listenerCount: (event: string) => number }
    const count = renderer.listenerCount("resize")
    expect(count).toBeGreaterThan(0)
    expect(count).toBeLessThanOrEqual(4)
    await setup.resize(80, 28)
    await setup.renderOnce()
    expect(renderer.listenerCount("resize")).toBeLessThanOrEqual(4)
  } finally {
    setup.renderer.destroy()
  }
})

test("an expanded edit diff renders one diff card", async () => {
  readyStore()
  const patch = [
    "--- a/long.py",
    "+++ b/long.py",
    "@@ -1,8 +1,8 @@",
    ...Array.from({ length: 8 }, (_, index) => `-old line ${index}`),
    ...Array.from({ length: 8 }, (_, index) => `+new line ${index}`),
  ].join("\n")
  const setup = await testRender(
    () => (
      <ToolCard
        tool={{
          id: "edit",
          name: "edit_file",
          summary: '{"path":"long.py"}',
          output: "",
          status: "ok",
          durationMs: 10,
          error: null,
        }}
        diff={{ path: "long.py", patch }}
      />
    ),
    { width: 100, height: 30 },
  )
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("new line 7")
    const header = setup.renderer.root.findDescendantById("tool-header-edit")
    if (!header) throw new Error("Tool header is missing")
    await setup.mockMouse.click(header.x + 3, header.y)
    await setup.renderOnce()
    const expanded = setup.captureCharFrame()
    expect(expanded).toContain("new line 7")
    expect(expanded.match(/long\.py/g)).toHaveLength(1)
  } finally {
    setup.renderer.destroy()
  }
})

test("the 60-column activity row keeps retry status visible without a queue indicator", async () => {
  const store = readyStore()
  store.running(true)
  store.providerRetry({
    delayMs: 15500,
    attempt: 2,
    max: 5,
    model: "mock/model-a",
    code: "rate_limited",
  })
  store.queuedPrompts([{ id: "queued_waiting", text: "Follow-up" }])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 60,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("retry 2/5 · 15.5s")
    expect(frame).toContain("Esc cancel")
    expect(frame).not.toContain("1 queued")
    store.openDialog({ type: "pending" })
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("pending inputs")
  } finally {
    setup.renderer.destroy()
  }
})

test("delegated work and background jobs show live status on their own tool cards", async () => {
  const store = readyStore()
  store.messages([answer({ content: "" })])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  const push = (seq: number, type: string, data: Record<string, unknown>) =>
    internal(store).handleEvent({ seq, type, data })
  const explorer = { task_call_id: "delegate", session_id: "child-a", subagent: "explore" }
  const reviewer = { task_call_id: "delegate", session_id: "child-b", subagent: "review" }
  const job = { tool_call_id: "shell", id: "job_a" }

  try {
    push(1, "tool.start", { tool_call_id: "delegate", message_id: "answer", name: "task" })
    push(2, "subagent.start", explorer)
    push(3, "subagent.start", reviewer)
    push(4, "subagent.event", { ...explorer, event: "tool.start", data: { name: "read_file" } })
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    let row = frame.split("\n").find((line) => line.includes("explore")) ?? ""
    expect(row).toContain("read_file")
    row = frame.split("\n").find((line) => line.includes("review")) ?? ""
    expect(row).toContain("Starting")

    push(5, "subagent.end", { ...explorer, status: "completed" })
    push(6, "subagent.end", { ...reviewer, status: "cancelled" })
    push(7, "tool.end", { tool_call_id: "delegate", status: "ok", output: "Child result" })
    push(8, "tool.start", { tool_call_id: "shell", message_id: "answer", name: "bash" })
    push(9, "job.started", { ...job, status: "running", lines_read: 0 })
    push(10, "tool.end", { tool_call_id: "shell", status: "ok", output: "started job_a" })
    push(11, "run.end", { reason: "completed" })
    push(12, "job.progress", { ...job, status: "running", lines_read: 3 })
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    row = frame.split("\n").find((line) => line.includes("explore")) ?? ""
    expect(row).toContain("Done")
    row = frame.split("\n").find((line) => line.includes("review")) ?? ""
    expect(row).toContain("Cancelled")
    expect(frame).toContain("Background job running · 3 output lines")
    expect(store.running()).toBe(false)

    push(13, "job.completed", { ...job, status: "failed", lines_read: 4, returncode: 7 })
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Background job failed · 4 output lines · exit 7")
  } finally {
    setup.renderer.destroy()
  }
})

test("Escape dismisses the inline picker without clearing the draft", async () => {
  const store = readyStore()
  store.files(["lib/alpha.ts", "src/beta.ts"])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("@li")
    await setup.renderOnce()
    expect(setup.renderer.root.findDescendantById("inline-menu")).toBeDefined()
    setup.mockInput.pressEscape()
    await settle()
    await setup.renderOnce()
    expect(store.promptText()).toBe("@li")
    expect(setup.renderer.root.findDescendantById("inline-menu")).toBeUndefined()
    expect(store.dialog()).toBeNull()
    setup.mockInput.typeText("b")
    await setup.renderOnce()
    expect(store.promptText()).toBe("@lib")
    expect(setup.renderer.root.findDescendantById("inline-menu")).toBeDefined()
  } finally {
    setup.renderer.destroy()
  }
})

test("typing between Escape presses prevents a rewind dialog", async () => {
  const store = readyStore()
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEscape()
    await settle()
    setup.mockInput.typeText("x")
    await setup.renderOnce()
    expect(store.promptText()).toBe("x")
    setup.mockInput.pressEscape()
    await settle()
    await setup.renderOnce()
    expect(store.promptText()).toBe("")
    expect(store.dialog()).toBeNull()
    setup.mockInput.pressEscape()
    await settle()
    await setup.renderOnce()
    expect(store.dialog()).toBeNull()
  } finally {
    setup.renderer.destroy()
  }
})

test("two consecutive Escape presses open rewind with a session", async () => {
  const store = readyStore()
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEscape()
    await settle()
    setup.mockInput.pressEscape()
    await settle()
    await setup.renderOnce()
    expect(store.dialog()?.type).toBe("rewind")
  } finally {
    setup.renderer.destroy()
  }
})

test("double Escape does not open rewind without a session", async () => {
  const store = readyStore()
  store.session(null)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEscape()
    await settle()
    setup.mockInput.pressEscape()
    await settle()
    await setup.renderOnce()
    expect(store.dialog()).toBeNull()
  } finally {
    setup.renderer.destroy()
  }
})

test("the tiny-terminal warning stays on one row at 40 columns", async () => {
  const store = readyStore()
  store.messages([answer({ content: "Working" })])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 40,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const rows = setup.captureCharFrame().split("\n")
    const warning = rows.findIndex((line) => line.includes("Terminal narrower"))
    expect(warning).toBeGreaterThanOrEqual(0)
    expect(rows[warning]).toContain("…")
    expect(rows[warning + 1] ?? "").not.toContain("some controls are clipped")
  } finally {
    setup.renderer.destroy()
  }
})
