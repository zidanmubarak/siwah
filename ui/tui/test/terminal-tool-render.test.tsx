import { expect, test } from "bun:test"
import { TextRenderable } from "@opentui/core"
import { testRender } from "@opentui/solid"
import { createSignal } from "solid-js"
import { type ToolView, TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { MAX_TOOL_LINES, ToolCard } from "../src/ui/ToolCard"

function ready() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

function tool(overrides: Partial<ToolView> = {}): ToolView {
  return {
    id: "terminal",
    name: "bash",
    summary: '{"command":"bun test"}',
    status: "ok",
    output: "output fixture",
    error: null,
    durationMs: 1800,
    ...overrides,
  }
}

test("running tool shows elapsed seconds and a live output tail until expanded", async () => {
  const store = ready()
  const running = tool({
    status: "running",
    durationMs: null,
    startedAt: Date.now() - 2500,
    output: "first line\nsecond line\nthird line\n",
  })
  const setup = await testRender(() => <ToolCard tool={running} />, { width: 90, height: 16 })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("running 2s")
    expect(setup.renderer.root.findDescendantById("tool-live-terminal")).toBeDefined()
    expect(frame).toContain("second line")
    expect(frame).toContain("third line")
    expect(frame).not.toContain("first line")
    store.toggleTool("terminal")
    await setup.renderOnce()
    expect(setup.renderer.root.findDescendantById("tool-live-terminal")).toBeUndefined()
    expect(setup.captureCharFrame()).toContain("first line")
  } finally {
    setup.renderer.destroy()
  }
})

test("collapsed shell output uses a single header and opens without replacing the tool", async () => {
  const store = ready()
  const setup = await testRender(() => <ToolCard tool={tool()} />, { width: 90, height: 16 })
  try {
    await setup.renderOnce()
    const card = setup.renderer.root.findDescendantById("tool-terminal")
    expect(card).toBeDefined()
    expect(setup.captureCharFrame()).toMatch(/bash\s+bun test/)
    expect(setup.captureCharFrame()).toContain("1.8s")
    expect(setup.captureCharFrame()).not.toContain("output fixture")
    store.toggleTool("terminal")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("output fixture")
    expect(setup.captureCharFrame()).toContain("output · 1 line")
    expect(setup.captureCharFrame()).toContain("copy")
    expect(setup.renderer.root.findDescendantById("tool-terminal")).toBe(card)
    store.toggleTool("terminal")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("output fixture")
  } finally {
    setup.renderer.destroy()
  }
})

test("tool status updates retain card identity and errors remain visible collapsed", async () => {
  ready()
  const [value, setValue] = createSignal(tool({ status: "running", durationMs: null }))
  const setup = await testRender(() => <ToolCard tool={value()} />, { width: 90, height: 16 })
  try {
    await setup.renderOnce()
    const card = setup.renderer.root.findDescendantById("tool-terminal")
    expect(setup.captureCharFrame()).toContain("running")
    setValue(
      tool({ status: "error", error: "actual failure\nsecond error line", durationMs: 2100 }),
    )
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("actual failure")
    expect(setup.captureCharFrame()).not.toContain("second error line")
    expect(setup.captureCharFrame()).toContain("2.1s")
    expect(setup.renderer.root.findDescendantById("tool-terminal")).toBe(card)
  } finally {
    setup.renderer.destroy()
  }
})

test("edit summary counts actual changed lines and reveals embedded diff on demand", async () => {
  const store = ready()
  const value = tool({ name: "edit_file", summary: "auth.ts", output: "", durationMs: 42 })
  const diff = {
    path: "auth.ts",
    patch: "--- a/auth.ts\n+++ b/auth.ts\n@@ -1 +1,2 @@\n-oldValue\n+newValue\n+extraValue\n",
  }
  const setup = await testRender(() => <ToolCard tool={value} diff={diff} />, {
    width: 90,
    height: 20,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toMatch(/edit\s+auth\.ts/)
    expect(setup.captureCharFrame()).toContain("+2 -1")
    expect(setup.captureCharFrame()).not.toContain("newValue")
    store.toggleTool("terminal")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("newValue")
  } finally {
    setup.renderer.destroy()
  }
})

test("wide ledger clips shell previews and preserves the full command on expansion", async () => {
  const store = ready()
  const command = `echo ${"segment ".repeat(15)}ledger-tail`
  const setup = await testRender(
    () => <ToolCard tool={tool({ summary: JSON.stringify({ command }) })} />,
    { width: 160, height: 20 },
  )
  try {
    await setup.renderOnce()
    const before = setup.captureCharFrame()
    expect(before).toMatch(/●\s+bash\s+echo/)
    expect(before).toContain("…")
    expect(before).not.toContain("ledger-tail")
    expect(before).not.toContain("output fixture")
    store.toggleTool("terminal")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("ledger-tail")
    expect(setup.captureCharFrame()).toContain("output fixture")
    expect(setup.renderer.root.findDescendantById("tool-command-terminal")).toBeDefined()
    store.toggleTool("terminal")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("ledger-tail")
  } finally {
    setup.renderer.destroy()
  }
})

test("failed shell with output only shows one useful diagnostic while collapsed", async () => {
  ready()
  const setup = await testRender(
    () => (
      <ToolCard
        tool={tool({
          status: "error",
          error: null,
          output: "Traceback\nModuleNotFoundError: missing module\nsummary",
        })}
      />
    ),
    { width: 100, height: 16 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("ModuleNotFoundError: missing module")
    expect(frame).not.toContain("Traceback")
    expect(frame).not.toContain("summary")
  } finally {
    setup.renderer.destroy()
  }
})

test("expanding failed shell output retains a diagnostic beyond the display limit", async () => {
  const store = ready()
  const output = `${"progress\n".repeat(MAX_TOOL_LINES)}TypeError: failed\nsummary`
  const setup = await testRender(() => <ToolCard tool={tool({ status: "error", output })} />, {
    width: 100,
    height: 16,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("TypeError: failed")
    store.toggleTool("terminal")
    await setup.renderOnce()
    const detail = setup.renderer.root.findDescendantById("tool-error-terminal")
    expect(detail instanceof TextRenderable && detail.plainText).toBe("TypeError: failed")
  } finally {
    setup.renderer.destroy()
  }
})

test("workspace shell prefix does not consume the command preview", async () => {
  const store = ready()
  store.session({
    id: "ledger-session",
    title: "Ledger",
    cwd: "D:/work/project",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  const command = "cd /d/work/project && sed -n '1,120p' src/main.py"
  const setup = await testRender(
    () => <ToolCard tool={tool({ summary: JSON.stringify({ command }) })} />,
    { width: 90, height: 18 },
  )
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toMatch(/bash\s+sed -n/)
    expect(setup.captureCharFrame()).not.toContain("/d/work/project")
    store.toggleTool("terminal")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("cd /d/work/project")
  } finally {
    setup.renderer.destroy()
  }
})

test("path-based lsp tools clip long paths from the tail", async () => {
  const store = ready()
  const path = "alpha/beta/gamma/delta/epsilon/zeta/eta/theta/iota/kappa/src/parser/app.py"
  const setup = await testRender(
    () => <ToolCard tool={tool({ name: "lsp_diagnostics", summary: JSON.stringify({ path }) })} />,
    { width: 70, height: 14 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("…")
    expect(frame).toContain("app.py")
    expect(frame).not.toContain("alpha")
    store.toggleTool("terminal")
    await setup.renderOnce()
    const expanded = setup.captureCharFrame()
    expect(expanded).toContain("alpha/beta")
    expect(expanded).toContain("parser/app.py")
  } finally {
    setup.renderer.destroy()
  }
})
