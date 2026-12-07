import { expect, test } from "bun:test"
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
