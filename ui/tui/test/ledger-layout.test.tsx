import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore, type UiMessage } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function batch(index: number, content: string, reasoning: string): UiMessage {
  return {
    id: `batch-${index}`,
    role: "assistant",
    content,
    reasoning,
    streaming: false,
    createdAt: "",
    reasoningOpen: false,
    diffs: [],
    toolCalls: [0, 1].map((step) => ({
      id: `batch-${index}-tool-${step}`,
      name: "bash",
      summary: JSON.stringify({ command: `cd /d/work/project && echo batch-${index}-${step}` }),
      status: "ok" as const,
      output: "output fixture",
      error: null,
      durationMs: 600,
    })),
  }
}

for (const layout of ["next", "classic"] as const) {
  test(`tool-only messages remain compact in a transcript (${layout})`, async () => {
    const store = new TuiStore()
    store.theme(resolveTheme("obsidian-dark", false))
    store.models({ providers: [], roles: { main: "mock/model-a" } })
    store.auth({ providers: [] })
    store.connection("online")
    store.showReasoning(true)
    store.session({
      id: "ledger-session",
      title: "Ledger layout",
      cwd: "D:/work/project",
      model: "mock/model-a",
      mode: "build",
      status: "idle",
      created_at: "",
      updated_at: "",
      metadata: {},
      last_event_seq: 0,
    })
    store.messages([
      batch(0, "", "Inspect project"),
      batch(1, " \n ", ""),
      batch(2, "", "Review files"),
    ])
    const setup = await testRender(() => <App store={store} initialize={false} layout={layout} />, {
      width: 100,
      height: 32,
    })
    try {
      await setup.renderOnce()
      const root = setup.renderer.root
      const check = () => {
        for (let index = 0; index < 3; index++) {
          const message = root.findDescendantById(`msg-batch-${index}`)
          const first = root.findDescendantById(`tool-header-batch-${index}-tool-0`)
          const second = root.findDescendantById(`tool-header-batch-${index}-tool-1`)
          if (!message || !first || !second) throw new Error("Missing ledger rows")
          expect(first.height).toBe(1)
          expect(second.y - first.y).toBe(1)
          expect(first.y - message.y).toBe(index === 1 ? 0 : 1)
          expect(message.height).toBe(index === 1 ? 2 : 3)
        }
        const frame = setup.captureCharFrame()
        expect(frame).toMatch(/bash\s+echo batch-/)
        expect(frame).not.toContain("/d/work/project")
        expect(frame).not.toContain("tools ·")
      }
      check()
      await setup.resize(75, 24)
      await setup.renderOnce()
      check()
      store.toggleReasoning("batch-2")
      await setup.renderOnce()
      expect(setup.captureCharFrame()).toContain("Review files")
      store.toggleReasoning("batch-2")
      await setup.renderOnce()
      check()
    } finally {
      setup.renderer.destroy()
    }
  })
}
