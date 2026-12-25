import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

for (const layout of ["classic", "next"] as const) {
  test(`welcome stays centered and retains composer identity on resize (${layout})`, async () => {
    const store = new TuiStore()
    store.theme(resolveTheme("obsidian-dark", false))
    store.models({ providers: [], roles: { main: "mock/model-a" } })
    store.auth({ providers: [] })
    store.connection("online")
    const setup = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 120,
      height: 40,
    })
    try {
      await setup.renderOnce()
      const root = setup.renderer.root
      const panel = root.findDescendantById("composer-panel")
      expect(panel).toBeDefined()
      await setup.mockInput.typeText("Keep this draft")
      for (const [width, height] of [
        [120, 29],
        [75, 24],
        [40, 20],
        [120, 40],
      ]) {
        await setup.resize(width, height)
        await setup.renderOnce()
        expect(root.findDescendantById("composer-panel")).toBe(panel)
        expect(store.promptText()).toBe("Keep this draft")
        expect(setup.captureCharFrame()).toContain("build")
        expect(setup.captureCharFrame()).toContain("ctx")
        if (panel) {
          expect(Math.abs(panel.x + panel.width / 2 - width / 2)).toBeLessThanOrEqual(2)
          expect(panel.y + panel.height).toBeLessThan(height)
        }
      }
    } finally {
      setup.renderer.destroy()
    }
  })
}

test("update notice badge opens the update action", async () => {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  store.models({ providers: [], roles: { main: "mock/model-a" } })
  store.auth({ providers: [] })
  store.connection("online")
  store.updateStatus({
    current: "0.3.1",
    latest: "0.4.0",
    available: true,
    repo: "zidanmubarak/siwah",
    source: "pyproject",
    commits_behind: 1,
    checked_at: "2026-01-01T00:00:00Z",
    can_apply: true,
  })
  let updates = 0
  store.applyUpdate = async () => {
    updates += 1
    store.openDialog({ type: "update" })
  }
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const rows = setup.captureCharFrame().split("\n")
    const row = rows.findIndex((line) => line.includes("/update"))
    expect(row).toBeGreaterThanOrEqual(0)
    const column = rows[row]?.indexOf("/update") ?? -1
    expect(column).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.click(column + 1, row)
    await setup.renderOnce()
    expect(updates).toBe(1)
    expect(store.dialog()?.type).toBe("update")
  } finally {
    setup.renderer.destroy()
  }
})
