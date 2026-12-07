import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function ready() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  store.models({ providers: [], roles: { main: "mock/model" } })
  store.auth({ providers: [] })
  store.connection("online")
  store.session({
    id: "flow-test",
    title: "Flow",
    cwd: "D:/fixture",
    model: "mock/model",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  store.todos([
    { id: "1", content: "Inspect project", status: "done" },
    { id: "2", content: "Implement fix", status: "in_progress" },
    { id: "3", content: "Run checks", status: "blocked" },
  ])
  return store
}

for (const layout of ["classic", "next"] as const) {
  test(`Zen Flow is docked and preserves the draft during a gate (${layout})`, async () => {
    const store = ready()
    const ui = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 120,
      height: 32,
    })
    try {
      await ui.renderOnce()
      const dock = ui.renderer.root.findDescendantById("composer-dock")
      const panel = dock?.findDescendantById("todo-panel")
      expect(panel).toBeTruthy()
      expect(panel?.height).toBe(1)
      expect(ui.captureCharFrame()).toContain("tasks 1/3")
      expect(ui.captureCharFrame()).toContain("1 blocked")
      await ui.mockInput.typeText("Keep my draft")
      store.permission({
        requestId: "p-flow",
        tool: "bash",
        kind: "shell",
        preview: "$ bun test",
        choices: ["once", "deny"],
      })
      await ui.renderOnce()
      expect(ui.captureCharFrame()).toContain("permission required")
      expect(ui.captureCharFrame()).not.toContain("tasks 1/3")
      expect(store.promptText()).toBe("Keep my draft")
      store.permission(null)
      await Bun.sleep(20)
      await ui.renderOnce()
      expect(ui.captureCharFrame()).toContain("tasks 1/3")
      expect(store.promptText()).toBe("Keep my draft")
      store.openDialog({ type: "todos" })
      await ui.renderOnce()
      expect(ui.captureCharFrame()).toContain("Run checks")
      expect(ui.captureCharFrame()).toContain("Inspect project")
      expect(ui.captureCharFrame()).toContain("Implement fix")
      store.closeDialog()
      await ui.renderOnce()
      expect(store.promptText()).toBe("Keep my draft")
    } finally {
      ui.renderer.destroy()
    }
  })
}

test("Zen Toast stays above the dock and dismisses one toast", async () => {
  const store = ready()
  const ui = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 80,
    height: 28,
  })
  try {
    await ui.renderOnce()
    store.toasts([
      { id: 1, text: "Checkpoint created", tone: "success" },
      { id: 2, text: "Provider error", tone: "error" },
    ])
    await ui.renderOnce()
    const dock = ui.renderer.root.findDescendantById("composer-dock")
    const toast = ui.renderer.root.findDescendantById("toast-1")
    expect(dock).toBeTruthy()
    expect(toast).toBeTruthy()
    if (dock && toast) expect(toast.y + toast.height).toBeLessThanOrEqual(dock.y)
    const rows = ui.captureCharFrame().split("\n")
    const row = rows.findIndex((line) => line.includes("Checkpoint created"))
    expect(row).toBeGreaterThanOrEqual(0)
    const column = rows[row].lastIndexOf("×")
    expect(column).toBeGreaterThanOrEqual(0)
    await ui.mockMouse.click(column, row)
    await ui.renderOnce()
    expect(store.toasts().map((item) => item.id)).toEqual([2])
  } finally {
    ui.renderer.destroy()
  }
})
