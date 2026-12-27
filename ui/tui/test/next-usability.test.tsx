import { expect, test } from "bun:test"
import { execFileSync } from "node:child_process"
import { appendFileSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { RGBA } from "@opentui/core"
import { testRender } from "@opentui/solid"
import type {
  BuddyStatus,
  ChatMessage,
  EventEnvelope,
  Meta,
  Session,
  TaskOutput,
  TaskView,
} from "../src/api/client"
import { DEFAULT_BUDDY_STATUS } from "../src/buddy"
import { commandCatalog, searchCommands } from "../src/commands"
import { type ToolView, TuiStore, type UiMessage } from "../src/state"
import { baseTheme, resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { projectName } from "../src/util"

type Internals = {
  api: Record<string, unknown>
  startStream: () => void
  handleEvent: (event: Partial<EventEnvelope>) => void
}

function session(id = "ses_next", cwd = "D:/work/siwah"): Session {
  return {
    id,
    cwd,
    model: "mock/model-a",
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
    parent_session_id: "ses_next",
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

function taskOutput(overrides: Partial<TaskOutput> = {}): TaskOutput {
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

function nextStore(api: Record<string, unknown> = {}, cwd?: string): TuiStore {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  store.models({ providers: [], roles: { main: "mock/model-a" } })
  store.auth({ providers: [] })
  store.connection("online")
  ;(store as unknown as Internals).api = api
  ;(store as unknown as Internals).startStream = () => {}
  store.session(session("ses_next", cwd ?? process.cwd()))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

function user(content = "Fix the cancellation path."): UiMessage {
  return {
    id: "u1",
    role: "user",
    content,
    reasoning: "",
    streaming: false,
    createdAt: "",
    toolCalls: [],
    diffs: [],
    reasoningOpen: false,
  }
}

function assistant(content = "I found the subtraction bug."): UiMessage {
  return {
    id: "a1",
    role: "assistant",
    content,
    reasoning: "",
    streaming: false,
    createdAt: "",
    toolCalls: [],
    diffs: [],
    reasoningOpen: false,
  }
}

async function settle(ui: Awaited<ReturnType<typeof testRender>>, rounds = 4) {
  for (let index = 0; index < rounds; index += 1) {
    await Promise.resolve()
    await ui.renderOnce()
  }
}

function widthsWithin(frame: string, width: number) {
  for (const line of frame.split("\n")) {
    expect(Bun.stringWidth(line)).toBeLessThanOrEqual(width)
  }
}

test("next layout holds geometry across widths and short heights while streaming", async () => {
  const store = nextStore()
  store.messages([user(), { ...assistant("streaming answer stays anchored"), streaming: true }])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(ui)
    for (const [width, height] of [
      [60, 20],
      [100, 32],
      [160, 44],
      [60, 14],
      [100, 18],
      [48, 12],
    ] as const) {
      await ui.resize(width, height)
      await ui.renderOnce()
      const frame = ui.captureCharFrame()
      widthsWithin(frame, width)
      expect(frame).toContain("›")
      if (height >= 18 && width >= 60) expect(frame).toContain("streaming answer")
    }

    await ui.resize(100, 32)
    await ui.renderOnce()
    ui.mockInput.typeText("keep this draft")
    await ui.renderOnce()
    expect(store.promptText()).toBe("keep this draft")
    await ui.resize(60, 18)
    await ui.renderOnce()
    expect(store.promptText()).toBe("keep this draft")
    expect(ui.captureCharFrame()).toContain("keep this draft")
  } finally {
    await ui.dispose()
  }
})

test("next welcome keeps identity and three hints, then drops decoration when short", async () => {
  const store = nextStore()
  const meta: Meta = {
    name: "siwah",
    version: "0.1.0",
    protocol: "0.1",
    daemon_started_at: "2026-01-01T00:00:00Z",
    capabilities: {
      sse_resume: true,
      permission_modes: ["ask"],
      permission_profile: "default",
      features: ["buddy"],
    },
    buddy: { ...DEFAULT_BUDDY_STATUS, enabled: true } as BuddyStatus,
  }
  store.meta(meta)
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    let frame = ui.captureCharFrame()
    expect(frame).toContain("SIWAH")
    expect(frame).toContain("a coding agent that learns with you")
    expect(frame).toContain("Where shall we begin?")
    const metaLine = frame.split("\n").find((line) => line.includes("v0.1.0")) ?? ""
    expect(metaLine.trim()).toBe("v0.1.0")
    expect(frame.match(/mock\/model-a/g)?.length ?? 0).toBe(1)
    expect(frame).toContain("/help")
    expect(frame).toContain("/tasks")
    expect(frame).toContain("/review")
    const welcomeLines = frame.split("\n")
    const hintRow = welcomeLines.findIndex((line) => line.includes("/help"))
    expect(hintRow).toBeGreaterThanOrEqual(0)
    expect(hintRow).toBeLessThan(
      welcomeLines.findIndex((line) => line.includes("Where shall we begin?")),
    )
    expect(frame).toContain("/buddy")
    expect(frame).toContain("read-only companion")
    expect(frame).toContain("○ idle")

    await ui.resize(100, 18)
    await ui.renderOnce()
    frame = ui.captureCharFrame()
    expect(frame).toContain("SIWAH")
    expect(frame).toContain("Where shall we begin?")
    expect(frame).not.toContain("a coding agent")
    expect(frame).not.toContain("/review")
    expect(frame).not.toContain("read-only companion")
    widthsWithin(frame, 100)
  } finally {
    await ui.dispose()
  }
})

test("next conversation collapses long replies", async () => {
  const store = nextStore()
  const longContent = Array.from({ length: 20 }, (_, index) => `answer-line-${index}`).join("\n")
  store.messages([user(), assistant(longContent)])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    expect(frame).not.toContain("YOU")
    expect(frame).not.toContain("SIWAH")
    const replyRow = frame.split("\n").find((line) => line.includes("answer-line-0")) ?? ""
    expect(replyRow.indexOf("answer-line-0")).toBe(2)
    expect(frame).toContain("Show full response · 20 lines")
    expect(frame).toContain("answer-line-0")
    expect(frame).not.toContain("answer-line-19")

    let lines = frame.split("\n")
    const expandRow = lines.findIndex((line) => line.includes("Show full response"))
    const expandCol = lines[expandRow]?.indexOf("Show full response") ?? -1
    await ui.mockMouse.click(expandCol + 2, expandRow)
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("Collapse response · 20 lines")
    expect(frame).toContain("answer-line-19")

    lines = frame.split("\n")
    const collapseRow = lines.findIndex((line) => line.includes("Collapse response"))
    const collapseCol = lines[collapseRow]?.indexOf("Collapse response") ?? -1
    await ui.mockMouse.click(collapseCol + 2, collapseRow)
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("Show full response · 20 lines")
    expect(frame).not.toContain("answer-line-19")
  } finally {
    await ui.dispose()
  }
})

test("next conversation keeps markdown tables, code, and links readable across widths", async () => {
  const store = nextStore()
  const longCode = `const long = "${"x".repeat(140)}-LONGEND"`
  const content = [
    "## Findings",
    "",
    "See [the guide](https://example.invalid/private-path) and `inline`.",
    "",
    "| Key | Detail |",
    "|---|---|",
    "| alpha | first row |",
    "| beta | a long cell description that wraps until TAILCELL |",
    "",
    "```ts",
    'const short = "ok"',
    longCode,
    "```",
  ].join("\n")
  store.messages([user("Check this table and code."), assistant(content)])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 60,
    height: 40,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    widthsWithin(frame, 60)
    expect(frame).toContain("Findings")
    expect(frame).toContain("the guide")
    expect(frame).toContain("inline")
    expect(frame).not.toContain("example.invalid")
    expect(frame).toContain("Key")
    expect(frame).toContain("Detail")
    expect(frame).toContain("alpha")
    expect(frame).toContain("TAILCELL")
    expect(frame).toContain("const short")
    expect(frame).toContain("LONGEND")
    expect(frame).not.toContain("Show full response")

    await ui.resize(100, 40)
    await settle(ui)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 100)
    for (const expected of ["the guide", "alpha", "TAILCELL", "const short", "LONGEND"]) {
      expect(frame).toContain(expected)
    }
    expect(frame).not.toContain("example.invalid")

    await ui.resize(160, 44)
    await settle(ui)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 160)
    for (const expected of ["the guide", "alpha", "TAILCELL", "const short", "LONGEND"]) {
      expect(frame).toContain(expected)
    }
    const lines = frame.split("\n")
    const heading = lines.find((line) => line.includes("Findings")) ?? ""
    expect(heading.indexOf("Findings")).toBe(14)
    const border = lines.find((line) => line.includes("╭──")) ?? ""
    expect(border.indexOf("╭")).toBe(14)
    for (const line of lines.map((value) => value.trimEnd())) {
      expect(Bun.stringWidth(line)).toBeLessThanOrEqual(146)
    }
  } finally {
    await ui.dispose()
  }
})

test("next tool group expands inline and separates the next reply", async () => {
  const store = nextStore()
  const output = ["first output", "second output", "third output"].join("\n")
  const calls: ToolView[] = [
    {
      id: "call_first",
      name: "bash",
      summary: "echo first",
      status: "ok",
      output,
      error: null,
      durationMs: 20,
    },
    {
      id: "call_second",
      name: "bash",
      summary: "echo second",
      status: "error",
      output: "failed output",
      error: "failed hard",
      durationMs: 30,
    },
  ]
  store.messages([
    user(),
    { ...assistant("I checked two commands."), toolCalls: calls },
    { ...assistant("Done after tools."), id: "a2" },
  ])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 80,
    height: 30,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    widthsWithin(frame, 80)
    expect(frame).toMatch(/●\s+bash\s+echo first/)
    expect(frame).toMatch(/×\s+bash\s+echo second/)
    expect(frame).toContain("20ms")
    expect(frame).toContain("error · 30ms")
    expect(frame).toContain("× failed hard")
    let lines = frame.split("\n")
    const firstRow = lines.findIndex((line) => line.includes("echo first"))
    const secondRow = lines.findIndex((line) => line.includes("echo second"))
    expect(secondRow).toBe(firstRow + 1)
    const doneRow = lines.findIndex((line) => line.includes("Done after tools."))
    expect(doneRow - secondRow).toBeGreaterThanOrEqual(3)

    await ui.mockMouse.click(10, firstRow)
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(store.isToolExpanded("call_first")).toBe(true)
    expect(store.isToolExpanded("call_second")).toBe(false)
    expect(frame).toContain("first output")
    expect(frame).toContain("second output")
    expect(frame).toContain("third output")
    expect(frame).toContain("▾ collapse")
    expect(frame).not.toContain("view full output")
    expect(frame).toContain("─")

    lines = frame.split("\n")
    const collapseRow = lines.findIndex((line) => line.includes("▾ collapse"))
    const collapseCol = lines[collapseRow]?.indexOf("▾ collapse") ?? -1
    expect(collapseRow).toBeGreaterThanOrEqual(0)
    await ui.mockMouse.click(collapseCol + 2, collapseRow)
    await settle(ui)
    expect(store.isToolExpanded("call_first")).toBe(false)
    expect(ui.captureCharFrame()).not.toContain("first output")
  } finally {
    await ui.dispose()
  }
})

test("command discovery surfaces next panels and removes deprecated entries", () => {
  const names = commandCatalog().map((command) => command.name)
  for (const name of [
    "/buddy",
    "/tasks",
    "/agents",
    "/sessions",
    "/models",
    "/cost",
    "/context",
    "/checkpoints",
    "/review",
  ]) {
    expect(names).toContain(name)
  }
  for (const removed of ["/evolve", "/eval", "/rollback", "/pause", "/resume"]) {
    expect(names).not.toContain(removed)
  }
  expect(searchCommands("buddy")[0]?.name).toBe("/buddy")
  expect(searchCommands("tasks")[0]?.name).toBe("/tasks")
})

test("next palette is a compact centered panel with accent only on the selected row", async () => {
  const store = nextStore()
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    store.openDialog({ type: "palette" })
    await settle(ui)
    const frame = ui.captureCharFrame()
    expect(frame).toContain("⌕")
    expect(frame).toContain("/connect")
    expect(frame).toContain("/models")
    expect(frame).toContain("esc close")
    const popup = ui.renderer.root.findDescendantById("dock-palette")
    expect(popup).toBeDefined()
    if (!popup) return
    expect(popup.width).toBeLessThanOrEqual(64)
    expect(popup.x).toBeGreaterThan(0)
    expect(popup.x + popup.width).toBeLessThanOrEqual(100)

    const theme = store.theme()
    const spans = ui.captureSpans().lines.flatMap((line) => line.spans)
    const selected = spans.find((span) => span.text.includes("/connect"))
    const other = spans.find((span) => span.text.includes("/models"))
    expect(selected?.fg.equals(RGBA.fromHex(String(theme.accent)))).toBe(true)
    expect(other?.fg.equals(RGBA.fromHex(String(theme.text)))).toBe(true)

    await ui.resize(56, 18)
    await settle(ui)
    const narrow = ui.renderer.root.findDescendantById("dock-palette")
    expect(narrow).toBeDefined()
    if (!narrow) return
    expect(narrow.x + narrow.width).toBeLessThanOrEqual(56)
    expect(narrow.y + narrow.height).toBeLessThanOrEqual(18)
  } finally {
    await ui.dispose()
  }
})

test("next activity inspector shows overview and detail, then stops, pages, and loads output", async () => {
  let tasks = [
    task({
      metadata: { subagent: "scout", background: true },
      error: "BOOM failure",
    }),
    task({
      id: "task_shell_job",
      type: "shell",
      title: "pytest -q",
      description: "Run the suite",
      status: "completed",
      child_session_id: null,
      originating_tool_call_id: "call_2",
      cancel_supported: false,
      progress_message: "Shell command completed",
      metadata: { job_id: "job_1" },
      output_reference: { kind: "file", id: "task_shell_job", bytes: 120, truncated: true },
      output_preview: "3 passed",
      started_at: "2026-01-01T00:00:05Z",
      updated_at: "2026-01-01T00:00:09Z",
      completed_at: "2026-01-01T00:00:09Z",
    }),
    task({
      id: "task_child",
      title: "Trace auth",
      parent_session_id: "ses_child",
      child_session_id: "ses_grand",
      status: "completed",
      metadata: { subagent: "explorer" },
    } as Partial<TaskView>),
  ]
  const outputRequests: Array<[string, number, number]> = []
  const cancelCalls: string[] = []
  let taskListCalls = 0
  const firstChunk = `${Array.from({ length: 40 }, (_, index) => `OUTPUT-LINE-${index}`).join("\n")}\n`
  const secondChunk = Array.from({ length: 20 }, (_, index) => `OUTPUT-LINE-${index + 40}`).join(
    "\n",
  )
  const store = nextStore({
    session: async (id: string) => session(id),
    messages: async () => ({
      messages: [
        chat({ id: "t1", seq: 1, role: "user", content: "Inspect child" }),
        chat({ id: "t2", seq: 2, role: "assistant", content: "CHILD_TRANSCRIPT_DETAIL" }),
      ],
    }),
    tasks: async () => {
      taskListCalls += 1
      return { tasks }
    },
    taskOutput: async (_sid: string, taskId: string, offset: number, limit: number) => {
      outputRequests.push([taskId, offset, limit])
      if (offset === 0) {
        return taskOutput({
          task_id: taskId,
          text: firstChunk,
          bytes: 1200,
          complete: false,
          output_reference: { kind: "session", id: "ses_child" },
        })
      }
      return taskOutput({
        task_id: taskId,
        text: secondChunk,
        offset,
        bytes: 1200,
        complete: true,
      })
    },
    cancelTask: async (_sid: string, taskId: string) => {
      cancelCalls.push(taskId)
      const updated: TaskView = {
        ...task({ metadata: { subagent: "scout", background: true } }),
        id: taskId,
        status: "cancelled",
        completed_at: "2026-01-01T00:00:10Z",
      }
      tasks = tasks.map((item) => (item.id === taskId ? updated : item))
      return updated
    },
  })
  await store.reloadTasks()
  store.openDialog({ type: "tasks" })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 120,
    height: 40,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    widthsWithin(frame, 120)
    expect(frame).toContain("activity inspector")
    expect(frame).toContain("3 tasks · 1 running")
    expect(frame).toContain("1/3")
    expect(frame).toContain("Scan repo")
    expect(frame).toContain("running")
    expect(frame).toContain("assignment")
    expect(frame).toContain("Look for issues")
    expect(frame).toContain("progress · Reading src/app.ts")
    expect(frame).toContain("BOOM failure")
    expect(frame).toContain("mode · background")
    expect(frame).toContain("tool call · call_1")
    expect(frame).toContain("reference · session")
    expect(frame).toContain("preview line two")
    expect(frame).toContain("child session · ses_child")
    expect(frame).toContain("child · ✓ completed · Trace auth")
    expect(frame).toContain("timeline")
    expect(frame).toContain("▸ view full output · Enter")
    expect(frame).toContain("▸ open transcript · t")
    expect(frame).toContain("◼ stop task · c")

    ui.mockInput.pressArrow("down")
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("2/3")
    expect(frame).toContain("pytest -q")
    expect(frame).toContain("job · job_1")
    expect(frame).toContain("reference · file · 120 bytes · truncated")
    expect(frame).toContain("task finished")
    expect(frame).not.toContain("◼ stop task")
    ui.mockInput.pressKey("c")
    await settle(ui)
    expect(cancelCalls).toEqual([])
    expect(store.toasts().some((toast) => toast.text.includes("already completed"))).toBe(true)

    ui.mockInput.pressArrow("up")
    await settle(ui)
    ui.mockInput.pressKey("c")
    await Bun.sleep(20)
    await settle(ui)
    expect(cancelCalls).toEqual(["task_agent_scan"])
    expect(store.tasks()[0]?.status).toBe("cancelled")
    expect(
      store.toasts().some((toast) => toast.text.includes("Task task_agent_scan · cancelled")),
    ).toBe(true)
    frame = ui.captureCharFrame()
    expect(frame).toContain("cancelled")
    expect(frame).toContain("task finished")

    const listCallsBeforeRefresh = taskListCalls
    ui.mockInput.pressKey("r")
    await Bun.sleep(20)
    await settle(ui)
    expect(taskListCalls).toBe(listCallsBeforeRefresh + 1)

    ui.mockInput.pressEnter()
    await Bun.sleep(20)
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("task output")
    expect(frame).toContain("task_agent_scan · cancelled · session · 1200 bytes")
    expect(frame).toContain("OUTPUT-LINE-0")
    expect(frame).not.toContain("OUTPUT-LINE-59")
    expect(frame).toContain("m load more")
    expect(outputRequests).toEqual([["task_agent_scan", 0, 200_000]])

    ui.mockInput.pressKey("\x1b[F")
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("OUTPUT-LINE-39")
    expect(ui.captureCharFrame()).not.toContain("OUTPUT-LINE-40")
    ui.mockInput.pressKey("m")
    await Bun.sleep(20)
    await settle(ui)
    expect(outputRequests).toEqual([
      ["task_agent_scan", 0, 200_000],
      ["task_agent_scan", firstChunk.length, 200_000],
    ])
    ui.mockInput.pressKey("\x1b[F")
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("OUTPUT-LINE-59")
    expect(ui.captureCharFrame()).not.toContain("m load more")

    ui.mockInput.pressKey("\x1b[H")
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("OUTPUT-LINE-0")

    ui.mockInput.pressEscape()
    await Bun.sleep(20)
    await settle(ui)
    expect(ui.captureCharFrame()).toContain("activity inspector")
    ui.mockInput.pressKey("t")
    await settle(ui)
    const dialog = store.dialog()
    expect(dialog?.type).toBe("actor-transcript")
    if (dialog?.type === "actor-transcript") {
      expect(dialog.sessionId).toBe("ses_child")
    }
  } finally {
    await ui.dispose()
  }
})

test("next activity inspector stays bounded when narrow, empty, or uncancellable", async () => {
  const store = nextStore()
  store.tasks([
    task({
      child_session_id: null,
      cancel_supported: false,
      metadata: { subagent: "scout" },
    }),
  ])
  store.openDialog({ type: "tasks" })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 56,
    height: 22,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    widthsWithin(frame, 56)
    expect(frame).toContain("activity inspector")
    expect(frame).toContain("1/1")
    expect(frame).toContain("Scan repo")
    expect(frame).toContain("scroll")
    for (let index = 0; index < 4; index += 1) {
      ui.mockInput.pressKey("]")
      await ui.renderOnce()
    }
    frame = ui.captureCharFrame()
    expect(frame).toContain("this task cannot be cancelled")
    ui.mockInput.pressKey("c")
    await settle(ui)
    expect(store.toasts().some((toast) => toast.text.includes("cannot be cancelled"))).toBe(true)

    store.tasks([])
    await settle(ui)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 56)
    expect(frame).toContain("0/0")
    expect(frame).toContain("No background agents or shell tasks yet.")
  } finally {
    await ui.dispose()
  }
})

test("next footer stays compact while activity status lives in the activity bar", async () => {
  const directory = mkdtempSync(join(tmpdir(), "siwah-next-footer-"))
  try {
    const git = (args: string[]) =>
      execFileSync("git", args, { cwd: directory, stdio: "ignore", timeout: 10_000 })
    git(["init", "-b", "siwah-test"])
    git(["config", "user.email", "test@example.invalid"])
    git(["config", "user.name", "Siwah Test"])
    writeFileSync(join(directory, "README.md"), "hello\n")
    git(["add", "README.md"])
    git(["commit", "-m", "init"])
    appendFileSync(join(directory, "README.md"), "dirty\n")

    const store = nextStore({}, directory)
    store.session({ ...session("ses_next", directory), metadata: { effort: "high" } })
    store.contextState({ window: 1_000_000, tokens: 46_500, percent: 4 })
    store.messages([user(), assistant()])
    store.running(true)
    store.activeRunId("run_1")
    store.runPhase({ label: "reading files", since: Date.now() })
    const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
      width: 140,
      height: 30,
    })
    try {
      await settle(ui)
      let frame = ui.captureCharFrame()
      widthsWithin(frame, 140)
      const footerRow =
        frame
          .split("\n")
          .find((line) => line.includes(`${projectName(directory)} · siwah-test*`)) ?? ""
      expect(footerRow).toContain("ctx 4%")
      expect(footerRow).toContain("46.5k/1M")
      expect(footerRow).toContain("effort high")
      expect(frame).not.toContain("░")
      expect(frame).not.toContain("ctrl+p commands")
      expect(frame).toContain("reading files")
      expect(frame).not.toContain("● reading files")
      expect(frame).not.toContain("enter steers active run")

      store.cancelling(true)
      await settle(ui)
      frame = ui.captureCharFrame()
      expect(frame).toContain("cancelling run…")
      expect(frame).not.toContain("◼ cancelling")
      expect(frame).not.toContain("reading files")

      store.cancelling(false)
      store.running(false)
      store.activeRunId(null)
      store.runPhase(null)
      await settle(ui)
      frame = ui.captureCharFrame()
      expect(frame).not.toContain("reading files")
      expect(frame).not.toContain("cancelling run")
      expect(frame).toContain("ctx 4%")
    } finally {
      await ui.dispose()
    }
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})

test("next tool-only steps stack without blank gaps between cards", async () => {
  const store = nextStore()
  const step = (id: string, summary: string, output: string): UiMessage => ({
    ...assistant(""),
    id,
    toolCalls: [
      {
        id: `call_${id}`,
        name: "bash",
        summary,
        status: "ok",
        output,
        error: null,
        durationMs: 10,
      },
    ],
  })
  store.messages([user(), step("a1", "echo one", "one"), step("a2", "echo two", "two")])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 80,
    height: 24,
  })
  try {
    await settle(ui)
    const frame = ui.captureCharFrame()
    widthsWithin(frame, 80)
    expect(frame).not.toContain("YOU")
    expect(frame).not.toContain("SIWAH")
    const lines = frame.split("\n")
    const firstRow = lines.findIndex((line) => line.includes("echo one"))
    const secondRow = lines.findIndex((line) => line.includes("echo two"))
    expect(firstRow).toBeGreaterThanOrEqual(0)
    expect(secondRow).toBe(firstRow + 1)
  } finally {
    await ui.dispose()
  }
})

function diffToolMessage(output: string): UiMessage {
  return {
    ...assistant(""),
    id: "a1",
    toolCalls: [
      {
        id: "call_diff",
        name: "bash",
        summary: "git diff",
        status: "ok",
        output,
        error: null,
        durationMs: 25,
      },
    ],
  }
}

test("next diff-like tool output renders as a diff and collapses from the bottom control", async () => {
  const store = nextStore()
  const diff = [
    "diff --git a/src/loop.py b/src/loop.py",
    "index 1111111..2222222 100644",
    "--- a/src/loop.py",
    "+++ b/src/loop.py",
    "@@ -1,2 +1,2 @@",
    "-old line 0",
    "-old line 1",
    "+new line 0",
    "+new line 1",
  ].join("\n")
  store.messages([user(), diffToolMessage(diff)])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    widthsWithin(frame, 100)
    const headerRow = frame.split("\n").findIndex((line) => line.includes("git diff"))
    expect(headerRow).toBeGreaterThanOrEqual(0)
    expect(frame).toContain("+2")
    expect(frame).toContain("-2")
    expect(frame).not.toContain("old line 0")

    await ui.mockMouse.click(10, headerRow)
    await settle(ui)
    expect(store.isToolExpanded("call_diff")).toBe(true)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 100)
    expect(frame).toContain("── src/loop.py ──")
    expect(frame).toContain("Changes")
    expect(frame).toContain("▾ collapse")
    expect(frame).not.toContain("diff --git")
    expect(frame).not.toContain("output · ")
    const theme = store.theme()
    const spans = ui.captureSpans().lines.flatMap((line) => line.spans)
    expect(spans.some((span) => span.bg.equals(RGBA.fromHex(String(theme.diffAddedBg))))).toBe(true)
    expect(spans.some((span) => span.bg.equals(RGBA.fromHex(String(theme.diffRemovedBg))))).toBe(
      true,
    )

    const lines = frame.split("\n")
    const collapseRow = lines.findIndex((line) => line.includes("▾ collapse"))
    const collapseCol = lines[collapseRow]?.indexOf("▾ collapse") ?? -1
    expect(collapseRow).toBeGreaterThanOrEqual(0)
    await ui.mockMouse.click(collapseCol + 2, collapseRow)
    await settle(ui)
    expect(store.isToolExpanded("call_diff")).toBe(false)
    frame = ui.captureCharFrame()
    expect(frame).not.toContain("── src/loop.py ──")
    expect(frame).not.toContain("new line 1")
  } finally {
    await ui.dispose()
  }
})

test("next long diff keeps the collapse control visible without scrolling", async () => {
  const store = nextStore()
  const diff = [
    "diff --git a/src/loop.py b/src/loop.py",
    "--- a/src/loop.py",
    "+++ b/src/loop.py",
    "@@ -1,40 +1,40 @@",
    ...Array.from({ length: 40 }, (_, index) => [
      `-old line ${index}`,
      `+new line ${index}`,
    ]).flat(),
  ].join("\n")
  store.messages([user(), diffToolMessage(diff)])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 24,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    widthsWithin(frame, 100)
    const headerRow = frame.split("\n").findIndex((line) => line.includes("git diff"))
    expect(headerRow).toBeGreaterThanOrEqual(0)
    expect(frame).toContain("+40")
    expect(frame).toContain("-40")

    await ui.mockMouse.click(10, headerRow)
    await settle(ui)
    expect(store.isToolExpanded("call_diff")).toBe(true)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 100)
    expect(frame).toContain("new line 39")
    expect(frame).toContain("▾ collapse")
    expect(frame).not.toContain("git diff")

    const lines = frame.split("\n")
    const collapseRow = lines.findIndex((line) => line.includes("▾ collapse"))
    const collapseCol = lines[collapseRow]?.indexOf("▾ collapse") ?? -1
    expect(collapseRow).toBeGreaterThanOrEqual(0)
    await ui.mockMouse.click(collapseCol + 2, collapseRow)
    await settle(ui)
    expect(store.isToolExpanded("call_diff")).toBe(false)
    frame = ui.captureCharFrame()
    expect(frame).toContain("git diff")
    expect(frame).not.toContain("new line 39")
  } finally {
    await ui.dispose()
  }
})

test("next oversized diff-like output truncates without a full-output link", async () => {
  const store = nextStore()
  const diff = [
    "diff --git a/big.py b/big.py",
    "--- a/big.py",
    "+++ b/big.py",
    "@@ -1,310 +1,310 @@",
    ...Array.from({ length: 310 }, (_, index) => [`-old ${index}`, `+new ${index}`]).flat(),
  ].join("\n")
  store.messages([user(), diffToolMessage(diff)])
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 24,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    const headerRow = frame.split("\n").findIndex((line) => line.includes("git diff"))
    await ui.mockMouse.click(10, headerRow)
    await settle(ui)
    expect(store.isToolExpanded("call_diff")).toBe(true)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 100)
    expect(frame).toContain("truncated at 600 lines")
    expect(frame).not.toContain("view full output")
    expect(frame.split("\n").some((line) => /^\s*output · /.test(line))).toBe(false)
  } finally {
    await ui.dispose()
  }
})

test("next Buddy uses static labeled states and hides its sprite when space is short", async () => {
  const store = nextStore()
  const meta: Meta = {
    name: "siwah",
    version: "0.1.0",
    protocol: "0.1",
    daemon_started_at: "2026-01-01T00:00:00Z",
    capabilities: {
      sse_resume: true,
      permission_modes: ["ask"],
      permission_profile: "default",
      features: ["buddy"],
    },
    buddy: { ...DEFAULT_BUDDY_STATUS, enabled: true, style: "sprite" } as BuddyStatus,
  }
  store.meta(meta)
  store.messages([user(), assistant()])
  store.openDialog({ type: "buddy" })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 56,
    height: 18,
  })
  try {
    await settle(ui)
    let frame = ui.captureCharFrame()
    widthsWithin(frame, 56)
    expect(frame).toContain("Buddy")
    expect(frame).toContain("○ idle")
    expect(frame).toContain("Ask Buddy for a read-only second opinion")
    expect((frame.match(/[▀▄█]/g) ?? []).length).toBe(0)

    await ui.resize(80, 24)
    await settle(ui)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 80)
    expect((frame.match(/[▀▄█]/g) ?? []).length).toBeGreaterThan(0)

    store.buddySubmitting(true)
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("… thinking")
    const firstBlocks = (frame.match(/[▀▄█]/g) ?? []).length
    await ui.renderOnce()
    expect((ui.captureCharFrame().match(/[▀▄█]/g) ?? []).length).toBe(firstBlocks)

    store.buddySubmitting(false)
    store.buddyError({ code: "buddy_provider_error", message: "temporary outage", retryable: true })
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("! caution")
    expect(frame).toContain("temporary outage")
    expect(frame).toContain("Press Enter to retry")

    store.buddyError(null)
    store.buddyTurns([
      {
        question: "Which approach?",
        reply: "Split parsing from IO.",
        provider: "mock",
        model: "model-a",
        readOnly: true,
        handoffAvailable: true,
      },
    ])
    await settle(ui)
    frame = ui.captureCharFrame()
    expect(frame).toContain("✓ success")
    expect(frame).toContain("Split parsing from IO.")
    expect(frame).toContain("Hand off to main agent")

    await ui.resize(56, 18)
    await settle(ui)
    frame = ui.captureCharFrame()
    widthsWithin(frame, 56)
    expect(frame).toContain("Buddy")
    expect(frame).toContain("✓ success")
    expect(frame).toContain("Hand off to main agent")
    ui.mockInput.pressKey("h", { meta: true })
    await settle(ui)
    expect(store.dialog()).toBeNull()
    expect(store.promptText()).toContain("Question: Which approach?")
    expect(store.promptText()).toContain("Suggestion: Split parsing from IO.")
    expect(
      store.toasts().some((toast) => toast.text.includes("Buddy suggestion added to the prompt")),
    ).toBe(true)
  } finally {
    await ui.dispose()
  }
})

test("NO_COLOR and monochrome keep next labels and colors readable", async () => {
  const previous = process.env.NO_COLOR
  process.env.NO_COLOR = "1"
  try {
    expect(resolveTheme("obsidian-dark").name).toBe("mono")
    const store = nextStore()
    const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
      width: 80,
      height: 24,
    })
    try {
      await ui.renderOnce()
      const frame = ui.captureCharFrame()
      widthsWithin(frame, 80)
      expect(frame).toContain("SIWAH")
      expect(frame).toContain("Where shall we begin?")
      expect(frame).toContain("ctx")
      expect(baseTheme("obsidian-dark").accent).toBe("#DABB79")
    } finally {
      await ui.dispose()
    }
  } finally {
    if (previous === undefined) delete process.env.NO_COLOR
    else process.env.NO_COLOR = previous
  }
})
