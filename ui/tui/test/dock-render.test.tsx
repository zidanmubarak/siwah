import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

for (const layout of ["classic", "next"] as const) {
  test(`dock palette preserves draft and closes at ${layout} layout`, async () => {
    const store = new TuiStore()
    store.theme(resolveTheme("obsidian-dark", false))
    store.models({ providers: [], roles: { main: "mock/model-a" } })
    store.connection("online")
    const setup = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 100,
      height: 32,
    })
    try {
      await setup.renderOnce()
      setup.mockInput.typeText("keep draft")
      store.openDialog({ type: "palette" })
      await setup.renderOnce()
      expect(setup.renderer.root.findDescendantById("dock-palette")).toBeDefined()
      setup.mockInput.typeText("models")
      await setup.renderOnce()
      expect(setup.captureCharFrame()).toContain("/models")
      expect(store.promptText()).toBe("keep draft")
      await setup.resize(55, 20)
      await setup.renderOnce()
      const popup = setup.renderer.root.findDescendantById("dock-palette")
      expect(popup).toBeDefined()
      if (popup) expect(popup.y + popup.height).toBeLessThanOrEqual(20)
      setup.mockInput.pressEscape()
      await Bun.sleep(20)
      await setup.renderOnce()
      expect(store.dialog()).toBeNull()
      expect(store.promptText()).toBe("keep draft")
      expect(setup.renderer.root.findDescendantById("dock-palette")).toBeUndefined()
    } finally {
      setup.renderer.destroy()
    }
  })
}
