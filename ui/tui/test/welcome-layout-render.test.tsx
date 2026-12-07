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
