import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import type { ChatMessage, Session } from "../src/api/client"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"

type Internals = {
  api: unknown
  startStream: (id: string) => void
}

function session(id: string, overrides: Partial<Session> = {}): Session {
  return {
    id,
    cwd: "D:/fixture",
    model: "mock/model",
    mode: "build",
    title: id,
    status: "idle",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    metadata: {},
    last_event_seq: 0,
    ...overrides,
  }
}

function chat(
  overrides: Partial<ChatMessage> & Pick<ChatMessage, "id" | "seq" | "role">,
): ChatMessage {
  return {
    content: "",
    reasoning: "",
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  }
}

function ready(apiOverrides: Record<string, unknown> = {}) {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  ;(store as unknown as Internals).api = {
    session: async (id: string) => session(id),
    messages: async () => ({ messages: [] }),
    ...apiOverrides,
  }
  ;(store as unknown as Internals).startStream = () => {}
  store.session(session("parent", { title: "Parent" }))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

const transcriptMessages: ChatMessage[] = [
  chat({ id: "u1", seq: 1, role: "user", content: "Review the UI" }),
  chat({
    id: "a1",
    seq: 2,
    role: "assistant",
    content: "# Child Report\n\nFound **issue**.",
    tool_calls: [
      {
        id: "call_read",
        name: "read_file",
        arguments: { path: "src/app.ts" },
        arguments_valid: true,
      },
    ],
    tool_outcomes: { call_read: { status: "ok", error: null, duration_ms: 12 } },
    tool_outputs: { call_read: "export const x = 1" },
  }),
]

test("transcript dialog renders child markdown and tools without switching the parent session", async () => {
  const store = ready({
    session: async (id: string) =>
      id === "child" ? session("child", { title: "Child review", status: "running" }) : session(id),
    messages: async (id: string) => ({ messages: id === "child" ? transcriptMessages : [] }),
  })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    store.openDialog({ type: "actor-transcript", sessionId: "child", title: "review · test" })
    await Promise.resolve()
    await ui.renderOnce()
    await ui.renderOnce()
    const frame = ui.captureCharFrame()
    expect(frame).toContain("transcript")
    expect(frame).toContain("Child Report")
    expect(frame).toContain("Found")
    expect(frame).toContain("src/app.ts")
    expect(frame).toContain("2 messages")
    expect(frame).toContain("1 tool")
    expect(frame).toContain("running")
    expect(store.session()?.id).toBe("parent")
    expect(store.messages()).toEqual([])
  } finally {
    await ui.dispose()
  }
})

test("transcript dialog loads earlier messages on demand", async () => {
  const records: ChatMessage[] = Array.from({ length: 85 }, (_, index) =>
    chat({
      id: `m${index}`,
      seq: index + 1,
      role: "assistant",
      content: `child message ${index}`,
    }),
  )
  const store = ready({
    session: async (id: string) => session(id),
    messages: async (id: string) => ({ messages: id === "child" ? records : [] }),
  })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    store.openDialog({ type: "actor-transcript", sessionId: "child", title: "long child" })
    await Promise.resolve()
    await ui.renderOnce()
    await ui.renderOnce()
    const earlier = ui.renderer.root.findDescendantById("actor-transcript-earlier")
    if (!earlier) throw new Error("Missing earlier messages control")
    expect(ui.captureCharFrame()).toContain("85 messages")
    await ui.mockMouse.click(earlier.x + 2, earlier.y)
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("child message 0")
  } finally {
    await ui.dispose()
  }
})

test("transcript dialog reports load errors and keeps the active session", async () => {
  const store = ready({
    session: async (id: string) => session(id),
    messages: async () => {
      throw new Error("child session missing")
    },
  })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    store.openDialog({ type: "actor-transcript", sessionId: "missing", title: "missing child" })
    await Promise.resolve()
    await ui.renderOnce()
    await ui.renderOnce()
    const frame = ui.captureCharFrame()
    expect(frame).toContain("child session missing")
    expect(frame).toContain("retry")
    expect(store.dialog()?.type).toBe("actor-transcript")
    expect(store.session()?.id).toBe("parent")
  } finally {
    await ui.dispose()
  }
})

test("transcript dialog refreshes the snapshot with r", async () => {
  let calls = 0
  const store = ready({
    session: async (id: string) => session(id),
    messages: async (id: string) => {
      if (id !== "child") return { messages: [] }
      calls += 1
      return {
        messages: [
          chat({
            id: `m${calls}`,
            seq: calls,
            role: "assistant",
            content: calls === 1 ? "FIRST_SNAPSHOT" : "SECOND_SNAPSHOT",
          }),
        ],
      }
    },
  })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    store.openDialog({ type: "actor-transcript", sessionId: "child", title: "refresh child" })
    await Promise.resolve()
    await ui.renderOnce()
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("FIRST_SNAPSHOT")
    ui.mockInput.pressKey("r")
    await Promise.resolve()
    await ui.renderOnce()
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("SECOND_SNAPSHOT")
    expect(calls).toBe(2)
  } finally {
    await ui.dispose()
  }
})
