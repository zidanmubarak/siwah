import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"

import { type ToolView, TuiStore, type UiMessage } from "../src/state"
import { baseTheme, resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function store(): TuiStore {
  const value = new TuiStore()
  value.theme(resolveTheme("obsidian-dark", false))
  value.models({ providers: [], roles: { main: "mock/model-a" } })
  value.auth({ providers: [] })
  value.connection("online")
  value.session({
    id: "ses_next",
    title: "next layout",
    cwd: "D:/work/siwah",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  return value
}

const user: UiMessage = {
  id: "u1",
  role: "user",
  content: "Fix the cancellation path so a pending approval leaves no dangling tool call.",
  reasoning: "",
  streaming: false,
  createdAt: "",
  toolCalls: [],
  diffs: [],
  reasoningOpen: false,
}

const assistant: UiMessage = {
  id: "a1",
  role: "assistant",
  content:
    "The loop persists the assistant tool call before dispatch. Cancellation must settle every unrecorded call.",
  reasoning: "",
  streaming: false,
  createdAt: "",
  toolCalls: [],
  diffs: [],
  reasoningOpen: false,
}

test("next layout removes the top bar and renders user prompts as cards", async () => {
  const value = store()
  value.messages([user, assistant])
  const setup = await testRender(() => <App store={value} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(setup.renderer.root.findDescendantById("session-tabs")).toBeUndefined()
    expect(frame).not.toContain("＋ new")
    expect(frame).not.toContain("◈ siwah")
    expect(frame).not.toContain("› you")
    expect(frame).toContain("Fix the cancellation path")
    expect(frame).toContain("The loop persists")
    expect(frame).toContain("unrecorded call")
    expect(frame).toContain("mock/model-a")
    expect(frame).toMatchSnapshot("next-conversation-100x32")
  } finally {
    setup.renderer.destroy()
  }
})

test("obsidian dark is the next-layout default", () => {
  const theme = baseTheme("obsidian-dark")
  expect(theme.background).toBe("#141414")
  expect(theme.accent).toBe("#DABB79")
})

test("next layout keeps tool cards outside the assistant rule", async () => {
  const value = store()
  const tool: ToolView = {
    id: "call_1",
    name: "read_file",
    summary: "math_utils.py",
    status: "ok",
    output: "    1  def add(a, b):\n    2      return a - b",
    error: null,
    durationMs: 12,
  }
  value.messages([
    user,
    {
      ...assistant,
      content: "I found the subtraction bug.",
      toolCalls: [tool],
      diffs: [
        {
          path: "math_utils.py",
          patch:
            "--- a/math_utils.py\n+++ b/math_utils.py\n@@ -1 +1 @@\n-return a - b\n+return a + b\n",
        },
      ],
    },
  ])
  const setup = await testRender(() => <App store={value} initialize={false} layout="next" />, {
    width: 120,
    height: 34,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/●\s+read\s+math_utils\.py/)
    expect(frame).toContain("math_utils.py")
    expect(frame).toContain("+1 -1")
    expect(frame).toMatchSnapshot("next-tools-120x34")
  } finally {
    setup.renderer.destroy()
  }
})

test("next layout renders a mermaid fence as diagram art", async () => {
  const value = store()
  value.messages([
    {
      ...assistant,
      content: "```mermaid\nflowchart LR\n  A[request] --> B[permission]\n```",
    },
  ])
  const setup = await testRender(() => <App store={value} initialize={false} layout="next" />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("mermaid")
    expect(frame).toContain("request")
    expect(frame).toContain("permission")
    expect(frame).toMatchSnapshot("next-mermaid-100x32")
  } finally {
    setup.renderer.destroy()
  }
})

test("next layout places permission in the transcript and styles the help modal", async () => {
  const value = store()
  value.messages([user, assistant])
  value.permission({
    requestId: "perm_next",
    tool: "bash",
    kind: "bash",
    preview: "$ pytest -q",
    choices: ["once", "session", "always", "deny"],
  })
  const permission = await testRender(
    () => <App store={value} initialize={false} layout="next" />,
    { width: 100, height: 30 },
  )
  try {
    await permission.renderOnce()
    expect(permission.captureCharFrame()).toContain("permission required")
    expect(permission.captureCharFrame()).toContain("$ pytest -q")
    expect(permission.captureCharFrame()).toMatchSnapshot("next-inline-permission-100x30")
  } finally {
    permission.renderer.destroy()
  }

  value.permission(null)
  value.openDialog({ type: "help" })
  const help = await testRender(() => <App store={value} initialize={false} layout="next" />, {
    width: 100,
    height: 30,
  })
  try {
    await help.renderOnce()
    expect(help.captureCharFrame()).toContain("siwah TUI")
    expect(help.captureCharFrame()).toMatchSnapshot("next-help-modal-100x30")
  } finally {
    help.renderer.destroy()
  }
})
