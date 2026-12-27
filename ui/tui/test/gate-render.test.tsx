import { expect, test } from "bun:test"
import { mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function ready() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", true))
  store.models({ providers: [], roles: { main: "mock/model" } })
  store.auth({ providers: [] })
  store.connection("online")
  store.session({
    id: "gate-session",
    title: "Gate test",
    cwd: "D:/fixture",
    model: "mock/model",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  return store
}

function dispatch(store: TuiStore, seq: number, type: string, data: Record<string, unknown>) {
  ;(store as unknown as { handleEvent: (event: unknown) => void }).handleEvent({
    seq,
    id: `event-${seq}`,
    session_id: store.session()?.id ?? "gate-session",
    type,
    data,
  })
}

for (const layout of ["classic", "next"] as const) {
  test(`Zen Gate pins permission to the dock and preserves the composer (${layout})`, async () => {
    const store = ready()
    const decisions: string[] = []
    store.resolvePermission = async (decision) => {
      decisions.push(decision)
      store.permission(null)
    }
    const ui = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 100,
      height: 32,
    })
    try {
      await ui.renderOnce()
      await ui.mockInput.typeText("Keep the composer draft")
      await ui.renderOnce()
      const composer = ui.renderer.root.findDescendantById("composer-panel")
      expect(composer).toBeDefined()
      store.permission({
        requestId: "gate-1",
        tool: "bash",
        kind: "bash",
        preview: "$ bun install",
        choices: ["once", "deny"],
      })
      await Bun.sleep(20)
      await ui.renderOnce()
      const frame = ui.captureCharFrame()
      const dock = ui.renderer.root.findDescendantById("composer-dock")
      expect(dock?.findDescendantById("permission-panel")).toBeDefined()
      expect(frame).toContain("permission required")
      expect(frame).toContain("$ bun install")
      expect(frame).toContain("allow once")
      expect(frame).not.toContain("always allow")
      expect(frame).not.toContain("Keep the composer draft")
      expect(store.promptText()).toBe("Keep the composer draft")
      expect(ui.renderer.root.findDescendantById("composer-panel")).toBe(composer)
      ui.mockInput.pressKey("a") // not offered by this request
      ui.mockInput.pressKey("o", { ctrl: true }) // not an approval alias
      expect(decisions).toEqual([])
      ui.mockInput.pressKey("v")
      await ui.renderOnce()
      expect(store.dialog()?.type).toBe("permission-preview")
      ui.mockInput.pressKey("o")
      ui.mockInput.pressEnter()
      expect(decisions).toEqual([])
      ui.mockInput.pressEscape()
      await Bun.sleep(20)
      await ui.renderOnce()
      expect(store.dialog()).toBeNull()
      ui.mockInput.pressKey("o")
      await Bun.sleep(20)
      await ui.renderOnce()
      expect(decisions).toEqual(["once"])
      expect(store.promptText()).toBe("Keep the composer draft")
      expect(ui.renderer.root.findDescendantById("composer-panel")).toBe(composer)
      expect(ui.captureCharFrame()).toContain("Keep the composer draft")
    } finally {
      ui.renderer.destroy()
    }
  })
}

test("permission panel and preview dialog sanitize untrusted escape sequences", async () => {
  const store = ready()
  store.permission({
    sessionId: "gate-session",
    requestId: "p-escape",
    tool: "ba\u001b[31msh\u001b[0m",
    kind: "bash",
    preview: "$ run \u001b[32mok\u001b[0m\u001b]8;;https://x\u0007link\u001b]8;;\u0007",
    choices: ["once", "deny"],
  })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 30,
  })
  try {
    await ui.renderOnce()
    const frame = ui.captureCharFrame()
    expect(frame).toContain("bash")
    expect(frame).toContain("$ run oklink")
    expect(frame).not.toContain("[31m")
    expect(frame).not.toContain("[32m")
    expect(frame).not.toContain("\u001b")
    store.openDialog({ type: "permission-preview", preview: "full \u001b[31mred\u001b[0m" })
    await ui.renderOnce()
    const preview = ui.captureCharFrame()
    expect(preview).toContain("full red")
    expect(preview).not.toContain("[31m")
    expect(preview).not.toContain("\u001b")
  } finally {
    ui.renderer.destroy()
  }
})

test("permission preview disclosure stays inside the bounded panel", async () => {
  const store = ready()
  const lines = Array.from({ length: 12 }, (_, index) => `preview-line-${index + 1}`)
  store.permission({
    sessionId: "gate-session",
    requestId: "p-long",
    tool: "bash",
    kind: "bash",
    preview: lines.join("\n"),
    choices: ["once", "deny"],
  })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 30,
  })
  try {
    await ui.renderOnce()
    const frame = ui.captureCharFrame()
    expect(frame).toContain("preview-line-1")
    expect(frame).toContain("more lines")
    expect(frame).not.toContain("preview-line-12")
    const rows = frame.split("\n")
    const disclosure = rows.findIndex((line) => line.includes("more lines"))
    const choices = rows.findIndex((line) => line.includes("allow once"))
    expect(disclosure).toBeGreaterThanOrEqual(0)
    expect(choices).toBeGreaterThan(disclosure)
    expect(rows[disclosure]).toContain("9 more lines")
    const panel = ui.renderer.root.findDescendantById("permission-panel")
    const preview = ui.renderer.root.findDescendantById("permission-preview")
    expect(panel).toBeDefined()
    expect(preview).toBeDefined()
    if (panel && preview) {
      expect(preview.y + preview.height).toBeLessThanOrEqual(panel.y + panel.height)
      expect(preview.height).toBeLessThanOrEqual(4)
      expect(disclosure).toBeGreaterThanOrEqual(preview.y)
      expect(disclosure).toBeLessThan(preview.y + preview.height)
    }
  } finally {
    ui.renderer.destroy()
  }
})

test("rebound cancel binding denies and backs while Escape no longer denies", async () => {
  const dir = mkdtempSync(join(tmpdir(), "siwah-gate-"))
  const configPath = join(dir, "tui.json")
  writeFileSync(configPath, JSON.stringify({ keybinds: { cancel: "q" } }), "utf8")
  const previousConfig = process.env.SIWAH_TUI_CONFIG
  process.env.SIWAH_TUI_CONFIG = configPath
  const store = ready()
  const decisions: Array<[string, string | undefined]> = []
  store.resolvePermission = async (decision, reason) => {
    decisions.push([decision, reason])
  }
  store.permission({
    sessionId: "gate-session",
    requestId: "p-cancel",
    tool: "bash",
    kind: "bash",
    preview: "$ command",
    choices: ["once", "deny"],
  })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 80,
    height: 28,
  })
  try {
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("Q deny")
    ui.mockInput.pressEscape()
    await Bun.sleep(20)
    expect(decisions).toEqual([])
    ui.mockInput.pressKey("q")
    await Bun.sleep(20)
    expect(decisions).toEqual([["deny", "Denied by user"]])

    decisions.length = 0
    store.permission(null)
    await ui.renderOnce()
    store.permission({
      sessionId: "gate-session",
      requestId: "p-cancel-2",
      tool: "bash",
      kind: "bash",
      preview: "$ another command",
      choices: ["once", "deny"],
    })
    await Bun.sleep(20)
    await ui.renderOnce()
    ui.mockInput.pressKey("d")
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("Reason:")
    ui.mockInput.pressKey("q")
    await ui.renderOnce()
    expect(decisions).toEqual([])
    expect(ui.captureCharFrame()).not.toContain("Reason:")
    ui.mockInput.pressKey("q")
    await Bun.sleep(20)
    expect(decisions).toEqual([["deny", "Denied by user"]])
  } finally {
    ui.renderer.destroy()
    if (previousConfig === undefined) delete process.env.SIWAH_TUI_CONFIG
    else process.env.SIWAH_TUI_CONFIG = previousConfig
    rmSync(dir, { recursive: true, force: true })
  }
})

test("pending permission decisions show progress and ignore repeat actions", async () => {
  const store = ready()
  let resolveDecision: (value: unknown) => void = () => {}
  const pending = new Promise<unknown>((resolve) => {
    resolveDecision = resolve
  })
  let calls = 0
  ;(store as unknown as { api: Record<string, unknown> }).api = {
    decidePermission: async () => {
      calls += 1
      return pending
    },
  }
  store.permission({
    sessionId: "gate-session",
    requestId: "p-wait",
    tool: "bash",
    kind: "bash",
    preview: "$ wait",
    choices: ["once", "session", "deny"],
  })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 30,
  })
  try {
    await ui.renderOnce()
    ui.mockInput.pressKey("o")
    await Bun.sleep(20)
    expect(calls).toBe(1)
    expect(store.permissionSubmitting()).toBe(true)
    expect(ui.captureCharFrame()).toContain("Waiting for response…")
    ui.mockInput.pressKey("o")
    ui.mockInput.pressKey("s")
    ui.mockInput.pressEnter()
    await Bun.sleep(20)
    expect(calls).toBe(1)
    resolveDecision({})
    await Bun.sleep(20)
    await ui.renderOnce()
    expect(store.permissionSubmitting()).toBe(false)
    expect(store.permission()).toBeNull()
  } finally {
    ui.renderer.destroy()
  }
})

test("child-attributed permission requests show the subagent label", async () => {
  const store = ready()
  store.permission({
    sessionId: "gate-session",
    requestId: "p-child",
    tool: "bash",
    kind: "shell",
    preview: "Run child command",
    choices: ["once", "deny"],
    subagent: "explore",
    childSessionId: "child",
    taskCallId: "delegate",
  })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 30,
  })
  try {
    await ui.renderOnce()
    const frame = ui.captureCharFrame()
    expect(frame).toContain("explore")
    expect(frame).toContain("subagent")
  } finally {
    ui.renderer.destroy()
  }
})

test("concurrent permission requests show the head label and waiting count", async () => {
  const store = ready()
  dispatch(store, 1, "permission.request", {
    request_id: "p-one",
    tool: "bash",
    kind: "bash",
    preview: "First command",
    choices: ["once", "deny"],
    subagent: "explore",
    session_id: "child-1",
    task_call_id: "delegate",
  })
  dispatch(store, 2, "permission.request", {
    request_id: "p-two",
    tool: "bash",
    kind: "bash",
    preview: "Second command",
    choices: ["once", "deny"],
    subagent: "review",
    session_id: "child-2",
    task_call_id: "delegate",
  })
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    let frame = ui.captureCharFrame()
    expect(frame).toContain("First command")
    expect(frame).toContain("explore")
    expect(frame).toContain("+1 more permission request waiting")
    expect(frame).not.toContain("Second command")

    dispatch(store, 3, "permission.resolved", { request_id: "p-one", decision: "once" })
    await Bun.sleep(20)
    await ui.renderOnce()
    frame = ui.captureCharFrame()
    expect(frame).toContain("Second command")
    expect(frame).toContain("review")
    expect(frame).not.toContain("First command")
    expect(frame).not.toContain("more permission request")
  } finally {
    ui.renderer.destroy()
  }
})

test("Zen Gate multi-select and custom answer keep the draft and submit only once", async () => {
  const store = ready()
  const answers: (string | null)[] = []
  store.answerQuestion = async (answer) => {
    answers.push(answer)
    store.question(null)
  }
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 60,
    height: 24,
  })
  try {
    await ui.renderOnce()
    await ui.mockInput.typeText("Unsent draft")
    store.question({
      sessionId: "gate-session",
      request_id: "q-gate",
      question: "Which checks?",
      options: [
        { label: "Unit", description: "Unit tests" },
        { label: "Lint", description: "Lint checks" },
      ],
      multiple: true,
      allow_custom: true,
    })
    await Bun.sleep(20)
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("Which checks?")
    ui.mockInput.pressKey("1")
    ui.mockInput.pressKey("2")
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("2 selected")
    ui.mockInput.pressTab()
    await ui.renderOnce()
    await ui.mockInput.typeText("Smoke")
    ui.mockInput.pressEnter()
    await Bun.sleep(20)
    await ui.renderOnce()
    expect(answers).toEqual(["Unit\nLint\nSmoke"])
    expect(store.promptText()).toBe("Unsent draft")
  } finally {
    ui.renderer.destroy()
  }
})
