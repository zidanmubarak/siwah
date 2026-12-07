import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore, type UiMessage } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function history(count: number): UiMessage[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `history-${index}`,
    role: index % 2 === 0 ? "user" : "assistant",
    content: `History ${index + 1}\n${"A long transcript line.\n".repeat(6)}`,
    reasoning: "",
    streaming: false,
    createdAt: "2026-01-01T00:00:00Z",
    toolCalls: [],
    diffs: [],
    reasoningOpen: false,
  }))
}

for (const layout of ["classic", "next"] as const) {
  test(`long resumed sessions keep composer and footer in viewport (${layout})`, async () => {
    const store = new TuiStore()
    store.theme(resolveTheme("obsidian-dark", false))
    store.models({ providers: [], roles: { main: "mock/model-a" } })
    store.auth({ providers: [] })
    store.connection("online")
    const setup = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 100,
      height: 36,
    })
    try {
      await setup.renderOnce()
      const root = setup.renderer.root
      const originalPanel = root.findDescendantById("composer-panel")
      if (!originalPanel) throw new Error("Composer panel is missing")
      const assertDock = (height: number) => {
        const region = root.findDescendantById("transcript-region")
        const transcript = root.findDescendantById("transcript")
        const dock = root.findDescendantById("composer-dock")
        const panel = root.findDescendantById("composer-panel")
        if (!region || !transcript || !dock || !panel)
          throw new Error("Missing active session layout")
        expect(panel).toBe(originalPanel)
        expect(transcript.height).toBeGreaterThan(0)
        expect(region.y + region.height).toBeLessThanOrEqual(dock.y)
        expect(dock.y).toBeGreaterThanOrEqual(0)
        expect(dock.height).toBeGreaterThan(panel.height)
        expect(dock.y + dock.height).toBeLessThanOrEqual(height)
        expect(panel.y + panel.height).toBeLessThanOrEqual(height)
        const frame = setup.captureCharFrame()
        expect(frame).toContain("Ask anything about your code")
        expect(frame).toContain("build")
        expect(frame).toContain("ctx")
      }
      // Simulate the messages signal populated when an existing session loads.
      store.messages(history(100))
      await setup.renderOnce()
      assertDock(36)
      for (const [width, height] of [
        [75, 24],
        [90, 40],
        [120, 30],
      ]) {
        await setup.resize(width, height)
        await setup.renderOnce()
        assertDock(height)
      }
      // Returning to an empty session must restore the same centered panel.
      store.messages([])
      await setup.renderOnce()
      const panel = root.findDescendantById("composer-panel")
      expect(panel).toBe(originalPanel)
      expect(setup.captureCharFrame()).toContain("Where shall we begin?")
      if (panel) expect(Math.abs(panel.x + panel.width / 2 - 60)).toBeLessThanOrEqual(2)
      store.messages(history(60))
      await setup.renderOnce()
      assertDock(30)
    } finally {
      setup.renderer.destroy()
    }
  })
}
