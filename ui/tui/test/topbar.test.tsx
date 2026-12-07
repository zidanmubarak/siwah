import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import type { Session } from "../src/api/client"
import { TuiStore } from "../src/state"
import { baseTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"

function session(id: string, title: string): Session {
  return {
    id,
    title,
    cwd: "D:/work/siwah",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  }
}

for (const layout of ["classic", "next"] as const) {
  test(`session navigation is available without a top bar (${layout})`, async () => {
    const store = new TuiStore()
    const theme = baseTheme("siwah-dark")
    store.theme(theme)
    store.models({ providers: [], roles: { main: "mock/model-a" } })
    store.auth({ providers: [] })
    store.connection("online")
    const first = session("first", "design")
    const second: Session = {
      ...session("second", "checks"),
      status: "running",
      metadata: { waiting_permission: true },
    }
    store.session(first)
    store.sessions([first, second])
    setActiveStore(store)
    setActiveTheme(theme)
    const setup = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 120,
      height: 36,
    })
    try {
      await setup.renderOnce()
      const root = setup.renderer.root
      expect(root.findDescendantById("session-tabs")).toBeUndefined()
      expect(root.findDescendantById("composer-panel")).toBeDefined()
      store.openDialog({ type: "sessions" })
      await setup.renderOnce()
      const frame = setup.captureCharFrame()
      expect(frame).toContain("design")
      expect(frame).toContain("checks")
      expect(frame).toContain("Waiting for permission")
      store.closeDialog()
      await setup.renderOnce()
      expect(root.findDescendantById("composer-panel")).toBeDefined()
      expect(root.findDescendantById("session-tabs")).toBeUndefined()
    } finally {
      setup.renderer.destroy()
    }
  })
}
