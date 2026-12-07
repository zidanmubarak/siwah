import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

for (const layout of ["classic", "next"] as const) {
  test(`Zen Float resizes and dismisses without losing draft in ${layout}`, async () => {
    const store = new TuiStore()
    store.theme(resolveTheme("obsidian-dark", false))
    store.connection("online")
    store.models({ providers: [], roles: { main: "mock/model-a" } })
    const setup = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 100,
      height: 32,
    })
    try {
      await setup.renderOnce()
      setup.mockInput.typeText("keep draft")
      store.openDialog({ type: "models" })
      await setup.renderOnce()
      expect(setup.renderer.root.findDescendantById("zen-float")).toBeDefined()
      expect(setup.captureCharFrame()).toContain("Search models")
      setup.mockInput.typeText("unknown")
      await setup.renderOnce()
      expect(store.promptText()).toBe("keep draft")
      expect(setup.captureCharFrame()).toContain("No matching entries.")
      await setup.resize(35, 15)
      await setup.renderOnce()
      const modal = setup.renderer.root.findDescendantById("zen-float")
      expect(modal).toBeDefined()
      if (modal) {
        expect(modal.x + modal.width).toBeLessThanOrEqual(35)
        expect(modal.y + modal.height).toBeLessThanOrEqual(15)
      }
      setup.mockInput.pressEscape()
      await Bun.sleep(20)
      await setup.renderOnce()
      expect(store.dialog()).toBeNull()
      expect(store.promptText()).toBe("keep draft")
      store.openDialog({ type: "palette" })
      await setup.renderOnce()
      expect(setup.renderer.root.findDescendantById("dock-palette")).toBeDefined()
      expect(setup.renderer.root.findDescendantById("zen-float")).toBeUndefined()
    } finally {
      setup.renderer.destroy()
    }
  })
}
