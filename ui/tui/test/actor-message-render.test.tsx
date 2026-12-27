import { expect, test } from "bun:test"
import { type Renderable, RGBA, TextRenderable } from "@opentui/core"
import { testRender } from "@opentui/solid"
import { createSignal } from "solid-js"
import type { ActorEvent } from "../src/actorEvents"
import { type ToolView, TuiStore, type UiMessage } from "../src/state"
import { resolveTheme, type ThemeColor } from "../src/theme"
import { ActorDetail } from "../src/ui/ActorDetail"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { MarkdownText } from "../src/ui/MarkdownText"
import { ToolCard } from "../src/ui/ToolCard"

function concrete(color: ThemeColor, label: string): string {
  if (typeof color !== "string") throw new Error(`expected concrete ${label}`)
  return color
}

function ready() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

test("long cells and following prose remain visible", async () => {
  ready()
  const content = `| Name | Description |\n|---|---|\n| Test | ${"evidence ".repeat(20)}FINALCELL |\n\nFINALPARAGRAPH`
  const setup = await testRender(() => <MarkdownText content={content} streaming={false} />, {
    width: 48,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("FINALCELL")
    expect(frame).toContain("FINALPARAGRAPH")
  } finally {
    setup.renderer.destroy()
  }
})

test("wide tables keep the last column visible by stacking records", async () => {
  ready()
  const content = "| A | B | C | D |\n|---|---|---|---|\n| 一 | 二 | 三 | 最後 |\n\nAFTER"
  const setup = await testRender(() => <MarkdownText content={content} streaming={false} />, {
    width: 26,
    height: 20,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/D\s+最後/)
    expect(frame).toContain("AFTER")
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded child inspector stays mounted as events update the card", async () => {
  ready()
  const child = {
    id: "child-a",
    seq: 1,
    startSeq: 1,
    name: "explore",
    description: "Inspect parser",
    status: "running" as const,
    activity: "Starting",
    trace: "First event",
  }
  const initial: ToolView = {
    id: "delegate",
    name: "task",
    summary: "Inspect",
    status: "running",
    output: "",
    error: null,
    durationMs: null,
    children: [child],
  }
  const [tool, setTool] = createSignal(initial)
  const setup = await testRender(() => <ToolCard tool={tool()} />, { width: 100, height: 25 })
  try {
    await setup.renderOnce()
    const header = setup.renderer.root.findDescendantById("actor-header-delegate-child-a")
    if (!header) throw new Error("Missing child inspector header")
    await setup.mockMouse.click(header.x + 5, header.y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("First event")
    const detail = setup.renderer.root.findDescendantById("actor-detail-delegate-child-a")
    setTool({
      ...initial,
      children: [
        {
          ...child,
          seq: 2,
          activity: "read_file",
          trace: "First event\nSecond event",
        },
      ],
    })
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Second event")
    expect(setup.renderer.root.findDescendantById("actor-detail-delegate-child-a")).toBe(detail)
  } finally {
    setup.renderer.destroy()
  }
})

test("child inspector labels include descriptions and sanitize trace output", async () => {
  ready()
  const child = {
    id: "child-a",
    seq: 1,
    startSeq: 1,
    name: "explore",
    description: "Inspect parser",
    status: "running" as const,
    activity: "read_file",
    trace: "\x1b[31mFirst\x1b[0m\n\x1b]8;;https://x\x07link\x1b]8;;\x07",
  }
  const tool: ToolView = {
    id: "delegate",
    name: "task",
    summary: "Inspect",
    status: "running",
    output: "",
    error: null,
    durationMs: null,
    children: [child],
  }
  const setup = await testRender(() => <ToolCard tool={tool} />, { width: 100, height: 25 })
  try {
    await setup.renderOnce()
    const row =
      setup
        .captureCharFrame()
        .split("\n")
        .find((line) => line.includes("explore · Inspect parser")) ?? ""
    expect(row).toMatch(/◌\s+▸\s+explore · Inspect parser/)
    expect(row).toContain("read_file")
    const header = setup.renderer.root.findDescendantById("actor-header-delegate-child-a")
    if (!header) throw new Error("Missing child inspector header")
    await setup.mockMouse.click(header.x + 5, header.y)
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("First")
    expect(frame).toContain("link")
    expect(frame).not.toContain("\x1b")
  } finally {
    setup.renderer.destroy()
  }
})

test("actor header glyphs and colors distinguish statuses", async () => {
  const store = ready()
  const theme = store.theme()
  const cases = [
    ["running", "◌", "accent"],
    ["completed", "●", "success"],
    ["error", "×", "error"],
    ["failed", "×", "error"],
    ["cancelled", "!", "warning"],
  ] as const
  for (const [status, glyph, tone] of cases) {
    const setup = await testRender(
      () => <ActorDetail id={`status-${status}`} label="explore" status={status} width={60} />,
      { width: 60, height: 4 },
    )
    try {
      await setup.renderOnce()
      const line =
        setup
          .captureCharFrame()
          .split("\n")
          .find((row) => row.includes("explore")) ?? ""
      expect(line.trimStart().replace(/^│\s*/, "").startsWith(glyph)).toBe(true)
      const spans = setup.captureSpans().lines.flatMap((captured) => captured.spans)
      const glyphSpan = spans.find((span) => span.text.includes(glyph))
      expect(glyphSpan?.fg.equals(RGBA.fromHex(concrete(theme[tone], tone)))).toBe(true)
    } finally {
      setup.renderer.destroy()
    }
  }
})

test("expanded child inspector renders structured events and keeps the detail node stable", async () => {
  ready()
  const report = "# Report\n\n- finding"
  const child = {
    id: "child-events",
    seq: 1,
    startSeq: 1,
    name: "explore",
    description: "Inspect parser",
    status: "running" as const,
    activity: "read_file",
    trace: "legacy trace",
    text: report,
    events: [{ kind: "message" as const, id: "report", text: report, done: true }],
  }
  const initial: ToolView = {
    id: "delegate-events",
    name: "task",
    summary: "Inspect",
    status: "running",
    output: "",
    error: null,
    durationMs: null,
    children: [child],
  }
  const [tool, setTool] = createSignal(initial)
  const setup = await testRender(() => <ToolCard tool={tool()} />, { width: 100, height: 25 })
  try {
    await setup.renderOnce()
    const header = setup.renderer.root.findDescendantById(
      "actor-header-delegate-events-child-events",
    )
    if (!header) throw new Error("Missing child inspector header")
    await setup.mockMouse.click(header.x + 5, header.y)
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    expect(frame).toContain("Report")
    expect(frame).toContain("finding")
    expect(frame).toContain("live activity · 1 event")
    expect(frame).not.toContain("# Report")
    expect(frame).not.toContain("- finding")
    expect(frame).not.toContain("legacy trace")
    const detail = setup.renderer.root.findDescendantById(
      "actor-detail-delegate-events-child-events",
    )
    if (!detail) throw new Error("Missing child detail")
    const updatedEvents: ActorEvent[] = [
      ...child.events,
      { kind: "tool", id: "tool-1", name: "grep", summary: "parser", status: "ok" },
    ]
    setTool({
      ...initial,
      children: [
        {
          ...child,
          seq: 2,
          activity: "grep",
          events: updatedEvents,
        },
      ],
    })
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toContain("grep")
    expect(frame).toContain("parser")
    expect(frame).toContain("live activity · 2 events · 1 tool")
    expect(
      setup.renderer.root.findDescendantById("actor-detail-delegate-events-child-events"),
    ).toBe(detail)
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded child inspector opens the full transcript without collapsing", async () => {
  const store = ready()
  const child = {
    id: "child-a",
    seq: 1,
    startSeq: 1,
    name: "explore",
    description: "Inspect parser",
    status: "running" as const,
    activity: "read_file",
    trace: "legacy trace",
    text: "# Report",
    events: [{ kind: "message" as const, id: "report", text: "# Report", done: true }],
  }
  const tool: ToolView = {
    id: "delegate",
    name: "task",
    summary: "Inspect",
    status: "running",
    output: "",
    error: null,
    durationMs: null,
    children: [child],
  }
  const setup = await testRender(() => <ToolCard tool={tool} />, { width: 100, height: 25 })
  try {
    await setup.renderOnce()
    const header = setup.renderer.root.findDescendantById("actor-header-delegate-child-a")
    if (!header) throw new Error("Missing child inspector header")
    await setup.mockMouse.click(header.x + 5, header.y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("open full transcript")
    const action = setup.renderer.root.findDescendantById("actor-transcript-open-delegate-child-a")
    if (!action) throw new Error("Missing full transcript action")
    await setup.mockMouse.click(action.x + 2, action.y)
    expect(store.dialog()).toEqual({
      type: "actor-transcript",
      sessionId: "child-a",
      title: "explore · Inspect parser",
      status: "running",
    })
    expect(setup.renderer.root.findDescendantById("actor-detail-delegate-child-a")).toBeDefined()
  } finally {
    setup.renderer.destroy()
  }
})

test("legacy child inspector without events renders the trace fallback", async () => {
  ready()
  const child = {
    id: "legacy-child",
    seq: 1,
    startSeq: 1,
    name: "explore",
    description: "Inspect parser",
    status: "running" as const,
    activity: "Waiting for answer",
    trace: "[start] Inspect parser\n[waiting] question: Confirm · Proceed?",
  }
  const tool: ToolView = {
    id: "delegate-legacy",
    name: "task",
    summary: "Inspect",
    status: "running",
    output: "",
    error: null,
    durationMs: null,
    children: [child],
  }
  const setup = await testRender(() => <ToolCard tool={tool} />, { width: 100, height: 25 })
  try {
    await setup.renderOnce()
    const header = setup.renderer.root.findDescendantById(
      "actor-header-delegate-legacy-legacy-child",
    )
    if (!header) throw new Error("Missing legacy child inspector header")
    await setup.mockMouse.click(header.x + 5, header.y)
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("[waiting] question: Confirm · Proceed?")
    expect(frame).not.toContain("Question requested:")
  } finally {
    setup.renderer.destroy()
  }
})

test("background job inspector renders structured job events", async () => {
  ready()
  const tool: ToolView = {
    id: "delegate-job",
    name: "bash",
    summary: JSON.stringify({ command: "pytest -q" }),
    status: "ok",
    output: "",
    error: null,
    durationMs: null,
    backgroundJob: {
      id: "job-1",
      seq: 2,
      status: "completed",
      lines: 1,
      exitCode: 0,
      outputTail: "3 passed",
      command: "pytest -q",
      events: [
        {
          kind: "job",
          id: "job-1",
          status: "completed",
          command: "pytest -q",
          lines: 1,
          exitCode: 0,
          outputTail: "3 passed",
        },
      ],
    },
  }
  const setup = await testRender(() => <ToolCard tool={tool} />, { width: 90, height: 18 })
  try {
    await setup.renderOnce()
    const header = setup.renderer.root.findDescendantById("actor-header-delegate-job-job-1")
    if (!header) throw new Error("Missing job inspector header")
    await setup.mockMouse.click(header.x + 5, header.y)
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/● job pytest -q/)
    expect(frame).toContain("3 passed")
    expect(frame).toContain("copy")
  } finally {
    setup.renderer.destroy()
  }
})

test("idle activity bar shows active background work and disappears when it settles", async () => {
  const store = ready()
  store.session({
    id: "ses_actor_background",
    title: "Background work",
    cwd: "D:/fixture",
    model: "mock/model",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  const child = {
    id: "child",
    seq: 5,
    startSeq: 5,
    name: "explore",
    description: "Inspect parser",
    status: "running" as const,
    activity: "read_file",
  }
  const tool = (status: "running" | "completed"): ToolView => ({
    id: "delegate",
    name: "task",
    summary: "Inspect",
    status: "ok",
    output: "started",
    error: null,
    durationMs: null,
    children: [{ ...child, status }],
    backgroundJob: {
      id: "job",
      seq: 4,
      status,
      lines: 2,
      exitCode: null,
    },
  })
  const answer = (status: "running" | "completed"): UiMessage => ({
    id: "answer",
    role: "assistant",
    content: "",
    reasoning: "",
    streaming: false,
    createdAt: "",
    toolCalls: [tool(status)],
    diffs: [],
    reasoningOpen: false,
  })
  store.messages([answer("running")])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    expect(store.running()).toBe(false)
    const bar = setup.renderer.root.findDescendantById("activity-bar")
    expect(bar).toBeDefined()
    if (!bar) throw new Error("Missing activity bar")
    const nodes = (root: Renderable): Renderable[] =>
      root.getChildren().flatMap((node) => [node, ...nodes(node)])
    const label = nodes(bar)
      .filter((node): node is TextRenderable => node instanceof TextRenderable)
      .map((node) => node.plainText)
      .join(" ")
    expect(label).toContain("2 background tasks")
    expect(label).toContain("explore · Inspect parser")
    store.messages([answer("completed")])
    await setup.renderOnce()
    expect(setup.renderer.root.findDescendantById("activity-bar")).toBeUndefined()
  } finally {
    setup.renderer.destroy()
  }
})
