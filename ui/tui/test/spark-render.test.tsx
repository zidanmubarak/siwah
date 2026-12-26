import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore, type UiMessage } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function readyStore() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", true))
  store.models({ providers: [], roles: { main: "mock/model-a" } })
  store.auth({ providers: [] })
  store.connection("online")
  store.session({
    id: "spark-session",
    title: "Spark",
    cwd: process.cwd(),
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  return store
}
function answer(overrides: Partial<UiMessage> = {}): UiMessage {
  return {
    id: "spark-answer",
    role: "assistant",
    content: "",
    reasoning: "",
    streaming: true,
    createdAt: "",
    toolCalls: [],
    diffs: [],
    reasoningOpen: false,
    ...overrides,
  }
}
for (const layout of ["classic", "next"] as const) {
  test(`Spark stays above the composer, reflects events, and unmounts when idle (${layout})`, async () => {
    const store = readyStore()
    store.messages([answer()])
    store.running(true)
    const setup = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 110,
      height: 32,
    })
    try {
      await setup.renderOnce()
      const bar = () => setup.renderer.root.findDescendantById("activity-bar")
      const panel = setup.renderer.root.findDescendantById("composer-panel")
      const progress = bar()
      expect(progress).toBeDefined()
      if (!progress || !panel) throw new Error("Activity or composer missing")
      expect(progress.y).toBeLessThan(panel.y)
      expect(progress.height).toBe(1)
      expect(setup.captureCharFrame()).toContain("waiting for model")
      store.messages([answer({ reasoning: "Reasoning fixture" })])
      await setup.renderOnce()
      expect(setup.captureCharFrame()).toContain("thinking")
      store.messages([answer({ content: "Streaming response" })])
      await setup.renderOnce()
      expect(setup.captureCharFrame()).toContain("writing response")
      store.permission({
        requestId: "spark-permission",
        tool: "bash",
        kind: "bash",
        preview: "fixture",
        choices: ["deny"],
      })
      await setup.renderOnce()
      expect(bar()).toBeDefined()
      expect(setup.captureCharFrame()).toContain("permission required")
      store.permission(null)
      store.running(false)
      store.messages([answer({ content: "Done", streaming: false })])
      await setup.renderOnce()
      expect(bar()).toBeUndefined()
      expect(setup.renderer.root.findDescendantById("composer-panel")).toBe(panel)
    } finally {
      setup.renderer.destroy()
    }
  })
}
