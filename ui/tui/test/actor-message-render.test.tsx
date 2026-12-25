import { expect, test } from "bun:test"
import { type Renderable, TextRenderable } from "@opentui/core"
import { testRender } from "@opentui/solid"
import { createSignal } from "solid-js"
import { type ToolView, TuiStore, type UiMessage } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { MarkdownText } from "../src/ui/MarkdownText"
import { ToolCard } from "../src/ui/ToolCard"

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
    expect(setup.captureCharFrame()).toContain("explore · Inspect parser · read_file")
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
