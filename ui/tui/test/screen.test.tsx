import { expect, test } from "bun:test"
import type { ScrollBoxRenderable } from "@opentui/core"
import { testRender } from "@opentui/solid"

import type { McpStatus, ModelCatalog, Session } from "../src/api/client"
import { type ToolView, TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function readyStore(): TuiStore {
  const store = new TuiStore()
  store.theme(resolveTheme("siwah-dark", false))
  store.meta({
    name: "siwah",
    version: "0.1.0",
    protocol: "0.1",
    daemon_started_at: "2026-01-01T00:00:00Z",
    capabilities: {
      sse_resume: true,
      permission_modes: ["ask"],
      permission_profile: "default",
      features: [],
    },
  })
  store.models({
    providers: [
      {
        provider: "mock",
        models: [
          {
            id: "model-a",
            name: "Model A",
            context_window: 100_000,
            max_output: 8_000,
            supports_tools: true,
            supports_reasoning: true,
            native_api: "openai_chat",
          },
        ],
      },
    ],
    roles: { main: "mock/model-a" },
  })
  store.auth({
    providers: [
      {
        provider: "mock",
        api: "openai_chat",
        scheme: "bearer",
        env: "MOCK_API_KEY",
        env_set: false,
        file_set: true,
      },
    ],
  })
  store.sessions([])
  store.evolution({ tag: "evo-0", status: "idle", events: [] })
  const session: Session = {
    id: "ses_demo",
    title: "fix parser",
    cwd: "D:/work/siwah",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    metadata: {},
    last_event_seq: 0,
  }
  store.session(session)
  store.usage({
    input_tokens: 1200,
    output_tokens: 300,
    reasoning_tokens: 40,
    cache_read_tokens: 800,
    cache_write_tokens: 0,
    allowance: 0.000429,
    cost: 0,
    list_cost: 0.000429,
    steps: 3,
    context_window: 100_000,
    context_tokens: 2000,
    context_percent: 2,
  })
  store.connection("online")
  return store
}

function tool(): ToolView {
  return {
    id: "call_1",
    name: "read_file",
    summary: '{"path":"math_utils.py"}',
    status: "ok",
    output: "    1  def add(a, b):\n    2      return a - b",
    error: null,
    durationMs: 12,
  }
}

test("welcome screen snapshot and status bar", async () => {
  const store = readyStore()
  store.messages([])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("siwah")
    expect(frame).toContain("mock/model-a")
    expect(frame).toContain("2k/100k")
    expect(frame).toContain("2%")
    expect(frame).toMatchSnapshot("welcome-100x32")
  } finally {
    setup.renderer.destroy()
  }
})

test("welcome labels a no-auth provider as no key required", async () => {
  const store = readyStore()
  store.messages([])
  store.auth({
    providers: [
      {
        provider: "local",
        api: "openai_chat",
        scheme: "none",
        env: "LOCAL_API_KEY",
        env_set: false,
        file_set: false,
      },
    ],
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("/help explore")
    expect(frame).not.toContain("local: missing key")
  } finally {
    setup.renderer.destroy()
  }
})

test("welcome shows an available update", async () => {
  const store = readyStore()
  store.messages([])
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
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("New version available v0.4.0")
  } finally {
    setup.renderer.destroy()
  }
})

test("slash command palette overlays the welcome without reflow", async () => {
  const store = readyStore()
  store.messages([])
  store.promptText("/")
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("commands")
    expect(frame).toContain("/connect")
    expect(frame).toContain("Where shall we begin?")
  } finally {
    setup.renderer.destroy()
  }
})

test("@ completion lists files and folders", async () => {
  const store = readyStore()
  store.messages([])
  store.promptText("@li")
  store.files(["live_demo/", "live_demo/greet.py", "hello.py"])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("workspace files")
    expect(frame).toContain("live_demo/")
    expect(frame).toContain("greet.py")
    expect(frame).toContain("live_demo")
  } finally {
    setup.renderer.destroy()
  }
})

test("prompt exposes the permission mode and bypass badge", async () => {
  const store = readyStore()
  store.messages([])
  store.permissionMode("yolo")
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("AUTO")
  } finally {
    setup.renderer.destroy()
  }
})

test("write_file shows every line with numbers and a plus sign", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [
        {
          ...tool(),
          name: "write_file",
          summary: "hello.py",
          output: "line one\nline two",
        },
      ],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toMatch(/write\s+hello\.py/)
    expect(setup.captureCharFrame()).not.toContain("line one")
    store.toggleTool("call_1")
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/write\s+hello\.py/)
    expect(frame).toContain("1 + line one")
    expect(frame).toContain("2 + line two")
    expect(frame).not.toContain("content")
  } finally {
    setup.renderer.destroy()
  }
})

test("replacing an existing file is shown as an edit, not write_file", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [
        {
          ...tool(),
          name: "write_file",
          summary: "hello.py",
          output: "new line\n",
          edited: true,
        },
      ],
      diffs: [
        {
          path: "hello.py",
          patch: "--- a/hello.py\n+++ b/hello.py\n@@ -1 +1 @@\n-old line\n+new line\n",
        },
      ],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toMatch(/edit\s+hello\.py/)
    expect(setup.captureCharFrame()).toContain("+1 -1")
    expect(setup.captureCharFrame()).not.toContain("old line")
    store.toggleTool("call_1")
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/edit\s+hello\.py/)
    expect(frame).not.toMatch(/write\s+hello\.py/)
    expect(frame).toContain("old line")
    expect(frame).toContain("new line")
  } finally {
    setup.renderer.destroy()
  }
})

test("edit diffs keep line numbers and plus/minus signs", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [
        {
          path: "hello.py",
          patch:
            "--- a/hello.py\n+++ b/hello.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n",
        },
      ],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("-     return a - b")
    expect(frame).toContain("+     return a + b")
  } finally {
    setup.renderer.destroy()
  }
})

test("long user prompts are collapsed", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "u-long",
      role: "user",
      content: "line one\nline two\nline three\nline four\nline five",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("[pasted ~5 lines]")
    expect(frame).not.toContain("click to expand")
  } finally {
    setup.renderer.destroy()
  }
})

test("transcript, tool card and diff snapshot", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "u1",
      role: "user",
      content: "Fix the failing test in math_utils.py",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
    {
      id: "a1",
      role: "assistant",
      content: "## Plan\n\nRead the implementation and fix the subtraction bug.",
      reasoning: "The test expects addition; the implementation subtracts.",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [tool()],
      diffs: [
        {
          path: "math_utils.py",
          patch:
            "--- a/math_utils.py\n+++ b/math_utils.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n",
        },
      ],
      reasoningOpen: false,
    },
  ])
  store.todos([
    { id: "1", content: "read implementation", status: "done" },
    { id: "2", content: "fix subtraction", status: "in_progress" },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 34,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Fix the failing test")
    expect(frame).toContain("math_utils.py")
    expect(frame).toContain("fix subtraction")
    expect(frame).toContain("return a + b")
    expect(frame).toMatchSnapshot("transcript-120x34")
  } finally {
    setup.renderer.destroy()
  }
})

test("permission dialog snapshot", async () => {
  const store = readyStore()
  store.messages([])
  store.permission({
    requestId: "perm_1",
    toolCallId: "call_1",
    tool: "bash",
    kind: "bash",
    preview: "$ pytest -q",
    choices: ["once", "session", "always", "deny"],
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const permission = setup.captureCharFrame()
    expect(permission).toContain("permission required")
    expect(permission).toContain("allow once")
    expect(permission).toMatchSnapshot("permission-100x30")
  } finally {
    setup.renderer.destroy()
  }
})

for (const [name, previewText] of [
  ["half-width words", `$ ${"very-long-command-argument ".repeat(5)}`],
  ["repeated long words", `$ ${"very-long-command-argument ".repeat(40)}`],
] as const) {
  test(`wrapped long permission previews keep disclosure inside preview bounds at height 30 (${name})`, async () => {
    const store = readyStore()
    store.messages([])
    store.permission({
      requestId: "perm_wrapped",
      tool: "bash",
      kind: "bash",
      preview: previewText,
      choices: ["once", "deny"],
    })
    const setup = await testRender(() => <App store={store} initialize={false} />, {
      width: 60,
      height: 30,
    })
    try {
      await setup.renderOnce()
      const frame = setup.captureCharFrame()
      expect(frame).toContain("view full")
      const rows = frame.replace(/\n$/, "").split("\n")
      const preview = setup.renderer.root.findDescendantById("permission-preview")
      expect(preview).toBeDefined()
      if (!preview) return
      expect(preview.height).toBeLessThanOrEqual(4)
      const cueRow = rows.findIndex((line) => line.includes("view full with v"))
      expect(cueRow).toBeGreaterThanOrEqual(preview.y)
      expect(cueRow).toBeLessThan(preview.y + preview.height)
      const choicesRow = rows.findIndex((line) => line.includes("allow once"))
      expect(choicesRow).toBeGreaterThan(cueRow)
      expect(rows[choicesRow]).toContain("deny + reason")
    } finally {
      setup.renderer.destroy()
    }
  })
}

test("resize, paste and fast typing do not throw", async () => {
  const store = readyStore()
  store.messages([])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    await setup.resize(60, 20)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("siwah")
    setup.mockInput.pasteBracketedText("x".repeat(20_000))
    await setup.renderOnce()
    setup.mockInput.typeText("hello")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("hello")
  } finally {
    setup.renderer.destroy()
  }
})

test("large tool output is bounded inline", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [
        {
          ...tool(),
          output: Array.from({ length: 10_000 }, (_, index) => `line ${index + 1}`).join("\n"),
        },
      ],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/●\s+read\s/)
    expect(frame).not.toContain("line 1")
    expect(frame).not.toContain("line 10000")
    expect(frame).toMatchSnapshot("tool-inline-100x30")
  } finally {
    setup.renderer.destroy()
  }
})

test("click expands only the chosen tool", async () => {
  const store = readyStore()
  const output = Array.from({ length: 12 }, (_, index) => `line ${index + 1}`).join("\n")
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [
        { ...tool(), output },
        {
          ...tool(),
          id: "call_2",
          name: "glob",
          summary: '{"pattern":"**/*.py"}',
          output,
        },
      ],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 60,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    const rows = frame.split("\n")
    const row = rows.findIndex((line) => line.includes("math_utils.py"))
    expect(row).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.click(8, row)
    expect(store.isToolExpanded("call_1")).toBe(true)
    expect(store.isToolExpanded("call_2")).toBe(false)
    await setup.renderOnce()
    const bodyRow = setup
      .captureCharFrame()
      .split("\n")
      .findIndex((line) => line.includes("line 3"))
    expect(bodyRow).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.drag(8, bodyRow, 30, bodyRow)
    expect(store.isToolExpanded("call_1")).toBe(true)
    const header = setup.renderer.root.findDescendantById("tool-header-call_1")
    if (!header) throw new Error("Tool header is missing")
    await setup.mockMouse.click(header.x + 3, header.y)
    expect(store.isToolExpanded("call_1")).toBe(false)
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded tool output keeps the prompt and status visible", async () => {
  const store = readyStore()
  const output = Array.from({ length: 1_000 }, (_, index) => `line ${index + 1}`).join("\n")
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [{ ...tool(), output }],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  store.toggleTool("call_1")
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("line 1")
    expect(frame).toContain("Ask anything about your code")
    expect(frame).toContain("mock/model-a")
    expect(frame).toContain("2k/100k")
    expect(frame).toContain("2%")
  } finally {
    setup.renderer.destroy()
  }
})

test("assistant markdown renders emphasis without literal markers", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content:
        "Level 0-1 changes *harness data* only. **Bold** text, `code`, ~~gone~~, and [docs](https://example.test).",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("harness data")
    expect(frame).toContain("Bold")
    expect(frame).toContain("code")
    expect(frame).toContain("gone")
    expect(frame).toContain("docs")
    expect(frame).not.toContain("*harness")
    expect(frame).not.toContain("**Bold**")
    expect(frame).not.toContain("](https://example.test)")
  } finally {
    setup.renderer.destroy()
  }
})

test("ctrl+c copies a transcript selection", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "copy this answer text for the clipboard",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frameLines = setup.captureCharFrame().split("\n")
    const row = frameLines.findIndex((line) => line.includes("copy this"))
    expect(row).toBeGreaterThanOrEqual(0)
    const start = Math.max(0, frameLines[row]?.indexOf("copy this") ?? 4)
    await setup.mockMouse.drag(start, row, start + 30, row)
    setup.mockInput.pressKey("c", { ctrl: true })
    await setup.renderOnce()
    expect(
      store
        .toasts()
        .some((toast) => toast.text.startsWith("Copied") || toast.text.startsWith("Copy failed")),
    ).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("ctrl+c never cancels a running task without a selection", async () => {
  const store = readyStore()
  store.running(true)
  let aborts = 0
  store.abort = async () => {
    aborts += 1
  }
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressKey("c", { ctrl: true })
    await Bun.sleep(20)
    expect(aborts).toBe(0)
    expect(store.toasts().some((toast) => toast.text.includes("/quit"))).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("prompt text can be typed and deleted", async () => {
  const store = readyStore()
  store.messages([])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("hello")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("hello")
    for (let index = 0; index < 5; index += 1) setup.mockInput.pressBackspace()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("hello")
  } finally {
    setup.renderer.destroy()
  }
})

test("prompt box shows the context window from the model catalog", async () => {
  const store = readyStore()
  store.messages([])
  store.usage({
    input_tokens: 1200,
    output_tokens: 300,
    reasoning_tokens: 40,
    cache_read_tokens: 800,
    cache_write_tokens: 0,
    allowance: 0.000429,
    cost: 0,
    list_cost: 0.000429,
    steps: 3,
    context_window: null,
    context_tokens: 2000,
    context_percent: null,
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("2k/100k")
    expect(frame).toContain("2%")
  } finally {
    setup.renderer.destroy()
  }
})

test("running prompt shows the working spinner", async () => {
  const store = readyStore()
  store.messages([])
  store.running(true)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("waiting for model")
    expect(frame).toContain("mock/model-a")
  } finally {
    setup.renderer.destroy()
  }
})

test("reasoning is collapsed behind a label", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "done",
      reasoning: "A single line of reasoning.",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("reasoning")
    expect(frame).toContain("▸")
    expect(frame).not.toContain("A single line of reasoning.")
  } finally {
    setup.renderer.destroy()
  }
})

test("long commands truncate when collapsed and disclose the complete command on expand", async () => {
  const store = readyStore()
  const command =
    "echo alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega"
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [
        {
          ...tool(),
          name: "bash",
          summary: JSON.stringify({ command }),
          output: "alpha\r\n\r\nbeta\r\n",
        },
      ],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const collapsed = setup.captureCharFrame()
    expect(collapsed).not.toContain("omega")
    expect(collapsed).toContain("●")
    expect(collapsed).toContain("…")
    const row = collapsed.split("\n").findIndex((line) => line.includes("echo"))
    await setup.mockMouse.click(8, row)
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("omega")
    expect(frame).toContain("alpha")
    expect(frame).toContain("beta")
    expect(frame.split("\n").find((line) => line.includes("bash"))).toContain("…")
    expect(setup.renderer.root.findDescendantById(`tool-command-${tool().id}`)).toBeDefined()
  } finally {
    setup.renderer.destroy()
  }
})

test("cancelling a run clears running tool pulses", () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: true,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [{ ...tool(), status: "running", output: "" }],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  store.cancelRunningTools()
  expect(store.messages()[0]?.toolCalls[0]?.status).toBe("cancelled")
})

test("60-column layout stays usable", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "u1",
      role: "user",
      content: "Fix the failing test in math_utils.py",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
    {
      id: "a1",
      role: "assistant",
      content: "## Plan\n\nApply the minimal fix.",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [tool()],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 60,
    height: 20,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("math_utils.py")
    expect(frame).toContain("Ask anything about your code")
    expect(frame).toMatchSnapshot("narrow-60x20")
    const transcript = setup.renderer.root.findDescendantById("transcript") as ScrollBoxRenderable
    transcript.scrollTo(0)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Fix the failing test")
  } finally {
    setup.renderer.destroy()
  }
})

test("connect wizard lists configured providers", async () => {
  const store = readyStore()
  store.messages([])
  store.auth({
    providers: [
      {
        provider: "opencode-go",
        api: "openai_chat",
        scheme: "bearer",
        env: "OPENCODE_API_KEY",
        env_set: false,
        file_set: false,
      },
    ],
  })
  store.openDialog({ type: "connect" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("opencode-go")
    expect(frame).toContain("needs OPENCODE_API_KEY")
    expect(frame).toContain("A add provider presets")
  } finally {
    setup.renderer.destroy()
  }
})

test("context dialog shows a section breakdown", async () => {
  const store = readyStore()
  store.messages([])
  store.contextBreakdown({
    sections: [
      { name: "system", tokens: 1200, detail: "base template" },
      { name: "tools", tokens: 800, detail: "20 built-in tool schemas" },
      { name: "messages", tokens: 400, detail: "3 messages" },
    ],
    total: 2400,
    context_window: 128000,
    context_percent: 1.88,
    provider_input_tokens: 2300,
    cache_read_tokens: 100,
    cache_write_tokens: 50,
    cost: 0.01,
    allowance: 0.02,
  })
  store.openDialog({ type: "context" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("context breakdown")
    expect(frame).toContain("system")
    expect(frame).toContain("20 built-in tool schemas")
    expect(frame).toContain("Provider input")
    expect(frame).toContain("50%")
  } finally {
    setup.renderer.destroy()
  }
})

test("running bash activity names its directory and command preview", async () => {
  const store = readyStore()
  store.session({
    id: "ses_activity",
    cwd: "D:/work/project",
    model: "mock/model-a",
    mode: "build",
    title: "activity",
    status: "running",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    metadata: {},
    last_event_seq: 0,
  })
  store.running(true)
  store.messages([
    {
      id: "m1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: true,
      reasoningOpen: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [
        {
          id: "call_bash",
          name: "bash",
          summary: "$ cd lacak-v4 && npm test",
          status: "running",
          output: "",
          error: null,
          durationMs: null,
        },
      ],
      diffs: [],
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 28,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("running bash")
    expect(frame).toContain("lacak-v4 › npm test")
  } finally {
    setup.renderer.destroy()
  }
})

test("doctor dialog shows config warnings", async () => {
  const store = readyStore()
  store.meta((current) =>
    current
      ? {
          ...current,
          config_warnings: ["agent.effort=max can produce very large reasoning output"],
        }
      : current,
  )
  store.auth({ providers: [] })
  store.openDialog({ type: "doctor" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 34,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Config warnings")
    expect(frame).toContain("effort=max")
  } finally {
    setup.renderer.destroy()
  }
})

test("cost dialog reports cache hit and average input per step", async () => {
  const store = readyStore()
  store.messages([])
  store.usage((current) =>
    current
      ? {
          ...current,
          cache_hit_percent: 66.7,
          uncached_input_tokens: 400,
          avg_input_tokens: 400,
        }
      : current,
  )
  store.openDialog({ type: "cost" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 34,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("cache hit")
    expect(frame).toContain("66.7%")
    expect(frame).toContain("uncached input")
    expect(frame).toContain("avg input/step")
  } finally {
    setup.renderer.destroy()
  }
})

test("evolution rollback shows the diff and requires approval", async () => {
  const store = readyStore()
  store.evolution({ tag: "evo-1", status: "idle", events: [] })
  let rollbacks = 0
  store.evolutionDiff = async () => ({
    tag: "evo-1",
    previous_tag: "evo-0",
    diff: "diff --git a/prompts/system.md b/prompts/system.md\n+be concise",
    truncated: false,
  })
  store.rollbackEvolution = async () => {
    rollbacks += 1
  }
  store.openDialog({ type: "evolution" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("r")
    await new Promise((resolve) => setTimeout(resolve, 80))
    await setup.renderOnce()
    const preview = setup.captureCharFrame()
    expect(preview).toContain("diff --git")
    expect(preview).toContain("y approves rollback")
    expect(rollbacks).toBe(0)
    setup.mockInput.typeText("y")
    await new Promise((resolve) => setTimeout(resolve, 80))
    expect(rollbacks).toBe(1)
  } finally {
    setup.renderer.destroy()
  }
})

test("conversation tree dialog shows fork lineage", async () => {
  const store = readyStore()
  const base = store.session()
  if (!base) throw new Error("missing session fixture")
  store.sessions([
    base,
    {
      ...base,
      id: "ses_branch",
      title: "explore fix",
      created_at: "2026-01-01T01:00:00Z",
      updated_at: "2026-01-01T01:00:00Z",
      metadata: { forked_from: "ses_demo", fork_point_seq: 4 },
    },
    {
      ...base,
      id: "ses_grand",
      title: "grandchild",
      created_at: "2026-01-01T02:00:00Z",
      updated_at: "2026-01-01T02:00:00Z",
      metadata: { forked_from: "ses_branch", fork_point_seq: 2 },
    },
  ])
  store.openDialog({ type: "tree" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 110,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("conversation tree")
    expect(frame).toContain("fix parser")
    expect(frame).toContain("explore fix")
    expect(frame).toContain("fork@4")
    expect(frame).toContain("grandchild")
  } finally {
    setup.renderer.destroy()
  }
})

test("branch summary dialog shows the deterministic summary", async () => {
  const store = readyStore()
  store.branchSummary({
    session_id: "ses_demo",
    title: "fix parser",
    forked_from: null,
    branch_root: null,
    fork_point_seq: null,
    messages: 3,
    summary: "# Branch summary: fix parser\n\n## Goal\nFix the parser.",
    tokens: 42,
  })
  store.openDialog({ type: "summary" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("branch summary")
    expect(frame).toContain("fix parser")
    expect(frame).toContain("3 messages")
    expect(frame).toContain("Fix the parser")
  } finally {
    setup.renderer.destroy()
  }
})

test("agents dialog shows team tasks, members, and messages", async () => {
  const store = readyStore()
  store.messages([])
  store.teamBoard({
    team_id: "ses_demo",
    tasks: [
      {
        id: "t1",
        title: "Fix bug",
        status: "in_progress",
        owner: "alice",
        description: "",
        result: "",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ],
    members: [
      {
        name: "alice",
        session_id: "ses_child",
        role: "explore",
        status: "running",
        created_at: "2026-01-01T00:00:00Z",
      },
    ],
    messages: [
      {
        id: "m1",
        sender_id: "ses_demo",
        sender_name: "lead",
        recipient: "alice",
        text: "check logs",
        created_at: "2026-01-01T00:00:00Z",
        read: false,
      },
    ],
  })
  store.openDialog({ type: "agents" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("agents · team board")
    expect(frame).toContain("Fix bug")
    expect(frame).toContain("alice")
    expect(frame).toContain("check logs")
  } finally {
    setup.renderer.destroy()
  }
})

test("OpenRouter browser sign-in masks the one-time code and completes through the daemon", async () => {
  const store = readyStore()
  store.auth({
    providers: [
      {
        provider: "openrouter",
        api: "openai_chat",
        scheme: "bearer",
        browser_login: true,
        browser_method: "openrouter",
        env_set: false,
        file_set: false,
      },
    ],
  })
  const submissions: Array<[string, string, string | undefined]> = []
  store.startBrowserLogin = async (provider) => {
    expect(provider).toBe("openrouter")
    return { flow_id: "op-flow", url: "https://openrouter.ai/auth" }
  }
  store.finishBrowserLogin = async (provider, flow, code) => {
    submissions.push([provider, flow, code])
  }
  store.openDialog({ type: "connect" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("https://openrouter.ai/auth")
    setup.mockInput.typeText("test-code")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("test-code")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(submissions).toEqual([["openrouter", "op-flow", "test-code"]])
    expect(store.dialog()).toBeNull()
  } finally {
    setup.renderer.destroy()
  }
})

test("ChatGPT browser sign-in waits for callback confirmation without asking for an API key", async () => {
  const store = readyStore()
  store.auth({
    providers: [
      {
        provider: "chatgpt",
        api: "openai_responses",
        scheme: "bearer",
        browser_login: true,
        browser_method: "chatgpt",
        env_set: false,
        file_set: false,
      },
    ],
  })
  store.chatGPTAccounts = async () => []
  store.startBrowserLogin = async () => ({
    flow_id: "chat-flow",
    url: "https://auth.openai.com/",
  })
  store.finishBrowserLogin = async (provider, flow, code) => {
    expect([provider, flow, code]).toEqual(["chatgpt", "chat-flow", undefined])
  }
  store.openDialog({ type: "connect" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Continue with ChatGPT")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Add a ChatGPT account")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("https://auth.openai.com/")
    expect(setup.captureCharFrame()).not.toContain("Key:")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("You're using your ChatGPT plan")
  } finally {
    setup.renderer.destroy()
  }
})

test("model dialog lists models from the daemon catalog", async () => {
  const store = readyStore()
  store.messages([])
  store.models({
    providers: [
      {
        provider: "mock",
        models: [
          {
            id: "model-a",
            name: "Model A",
            context_window: 100_000,
            max_output: 8_000,
            supports_tools: true,
            supports_reasoning: true,
            native_api: "openai_chat",
          },
          {
            id: "model-b",
            name: "Model B",
            context_window: 200_000,
            max_output: 16_000,
            supports_tools: true,
            supports_reasoning: true,
            native_api: "openai_chat",
          },
        ],
      },
    ],
    roles: { main: "mock/model-a" },
  })
  store.openDialog({ type: "models" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("model-a")
    expect(frame).toContain("model-b")
    expect(frame).toContain("mock · ctx")
  } finally {
    setup.renderer.destroy()
  }
})

test("/models opens immediately and shows fast providers while the first provider waits", async () => {
  const store = readyStore()
  store.models(null)
  const auth = store.auth()?.providers?.[0]
  if (!auth) throw new Error("missing test provider")
  store.auth({
    providers: [
      { ...auth, provider: "slow" },
      { ...auth, provider: "fast" },
    ],
  })
  const slow = Promise.withResolvers<ModelCatalog>()
  const fast = Promise.withResolvers<ModelCatalog>()
  const api = { models: (name: string) => (name === "slow" ? slow.promise : fast.promise) }
  Object.assign(store, { api })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    setup.mockInput.typeText("/models")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Waiting for providers")
    fast.resolve({ providers: [{ provider: "fast", models: [{ id: "ready-model" }] }] })
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("ready-model")
    expect(store.modelsLoading()).toBe(true)
  } finally {
    slow.resolve({ providers: [{ provider: "slow" }] })
    await store.reloadModels()
    setup.renderer.destroy()
  }
})

test("/mcp displays known servers before their connection check finishes", async () => {
  const store = readyStore()
  const check = Promise.withResolvers<McpStatus>()
  const calls: boolean[] = []
  const snapshot = { servers: [{ name: "fixture", transport: "stdio", status: "unprobed" }] }
  Object.assign(store, {
    api: {
      mcpStatus: async (refresh: boolean) => {
        calls.push(refresh)
        return refresh ? check.promise : snapshot
      },
    },
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    setup.mockInput.typeText("/mcp")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("fixture")
    expect(setup.captureCharFrame()).toContain("Checking connections")
    expect(calls).toEqual([false, true])
  } finally {
    check.resolve(snapshot as McpStatus)
    await store.reloadMcp()
    setup.renderer.destroy()
  }
})

test("session dialog keeps long titles and paths in columns", async () => {
  const store = readyStore()
  const cwd = "C:\\Users\\USER01\\projects\\siwah\\a-very-long-workspace-name"
  const previous = process.env.SIWAH_WORKSPACE
  process.env.SIWAH_WORKSPACE = cwd
  store.messages([])
  store.sessions([
    {
      id: "session_with_a_long_identifier",
      title: "Session with a very long title that must not wrap into the detail column",
      cwd,
      mode: "build",
      model: "mock/model-a",
      status: "active",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
    },
    {
      id: "other_project",
      title: "Other project session",
      cwd: "C:\\Users\\USER01\\projects\\another-repo",
      mode: "build",
      model: "mock/model-a",
      status: "active",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ])
  store.openDialog({ type: "sessions" })
  const active = store.session()
  if (active) store.session({ ...active, cwd })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Session with a very")
    expect(frame).toContain("2h ago · mock/model-a")
    expect(frame).not.toContain("Other project session")
    expect(store.projectSessions()).toHaveLength(1)
    expect(store.otherSessions()).toHaveLength(1)
  } finally {
    setup.renderer.destroy()
    if (previous === undefined) delete process.env.SIWAH_WORKSPACE
    else process.env.SIWAH_WORKSPACE = previous
  }
})

test("connect wizard offers to create the default provider catalog", async () => {
  const store = readyStore()
  store.messages([])
  store.auth({ providers: [] })
  store.openDialog({ type: "connect" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("No providers are configured")
    expect(frame).toContain("Press Enter to add the built-in provider presets")
  } finally {
    setup.renderer.destroy()
  }
})

test("checkpoint dialog lists a checkpoint", async () => {
  const store = readyStore()
  store.messages([])
  store.checkpoints([
    {
      id: "cp_1",
      label: "initial",
      commit: "abc123",
      created_at: "2026-01-01T00:00:00Z",
    },
  ])
  store.openDialog({ type: "checkpoints" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Initial checkpoint")
  } finally {
    setup.renderer.destroy()
  }
})

test("rewind dialog warns before restoring", async () => {
  const store = readyStore()
  store.messages([])
  store.openDialog({
    type: "rewind",
    checkpoint: {
      id: "cp_1",
      label: "before edit",
      commit: "abc123",
      created_at: "2026-01-01T00:00:00Z",
    },
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("before edit")
    expect(frame).toContain("Restore unavailable")
    expect(frame).not.toContain("Enter restores")
  } finally {
    setup.renderer.destroy()
  }
})

test("rewind requires a complete preview for the selected checkpoint", async () => {
  const store = readyStore()
  let truncated = true
  const restored: (string | undefined)[] = []
  store.reviewChanges = async (scope, id) => ({
    scope,
    base: id,
    available: true,
    truncated,
    files: [{ path: "example.txt", status: "M", patch: "", truncated: false }],
  })
  store.rewind = async (id) => {
    restored.push(id)
  }
  store.openDialog({
    type: "rewind",
    checkpoint: { id: "cp_1", label: "before edit", created_at: "2026-01-01T00:00:00Z" },
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Preview incomplete")
    setup.mockInput.pressEnter()
    expect(restored).toEqual([])
    truncated = false
    setup.mockInput.pressKey("r")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("example.txt")
    expect(setup.captureCharFrame()).toContain("Enter restores")
    setup.mockInput.pressEnter()
    expect(restored).toEqual(["cp_1"])
  } finally {
    setup.renderer.destroy()
  }
})

test("user messages show pasted image chips", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "u1",
      role: "user",
      content: "describe this",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
      images: [{ id: "img_1", mime: "image/png", data: "YWJj", name: "pasted.png" }],
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 20,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("file")
    expect(frame).toContain("pasted.png")
    expect(frame).toContain("describe this")
  } finally {
    setup.renderer.destroy()
  }
})

test("mcp dialog lists servers and reconnect hint", async () => {
  const store = readyStore()
  store.mcpServers([
    {
      name: "bxnotes",
      transport: "stdio",
      description: "Benchmark notes",
      enabled: true,
      valid: true,
      status: "connected",
      tools: ["lookup_code"],
      latency_ms: 89,
    },
  ])
  store.messages([])
  store.openDialog({ type: "mcp" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("mcp servers")
    expect(frame).toContain("bxnotes")
    expect(frame).toContain("connected")
    expect(frame).toContain("Enter reconnects")
  } finally {
    setup.renderer.destroy()
  }
})

test("task panel can be hidden and restored", async () => {
  const store = readyStore()
  store.todos(
    Array.from({ length: 20 }, (_, index) => ({
      id: String(index + 1),
      content: `task ${index + 1}`,
      status: index < 3 ? "done" : "pending",
    })),
  )
  store.messages([
    {
      id: "u1",
      role: "user",
      content: "work",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 120,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("tasks 3/20")
    const collapsed = frame.split("\n")
    const row = collapsed.findIndex((line) => line.includes("▸ tasks"))
    expect(row).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.click(collapsed[row].indexOf("▸ tasks"), row)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("task 1")
    const list = setup.renderer.root.findDescendantById("todo-list") as ScrollBoxRenderable
    list.scrollTo(Infinity)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("task 20")
    const expanded = setup.captureCharFrame().split("\n")
    const header = expanded.findIndex((line) => line.includes("▾ tasks"))
    expect(header).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.click(expanded[header].indexOf("▾ tasks"), header)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("▸ tasks 3/20")
    expect(setup.captureCharFrame()).not.toContain("task 20")
  } finally {
    setup.renderer.destroy()
  }
})

test("edit_file renders one card with the diff embedded", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "a1",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [
        {
          ...tool(),
          name: "edit_file",
          summary: "hello.py",
          output: "",
        },
      ],
      diffs: [
        {
          path: "hello.py",
          patch:
            "--- a/hello.py\n+++ b/hello.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n",
        },
      ],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toMatch(/edit\s+hello\.py/)
    expect(setup.captureCharFrame()).not.toContain("return a + b")
    store.toggleTool("call_1")
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/edit\s+hello\.py/)
    expect(frame.match(/hello\.py/g)?.length ?? 0).toBe(1)
    expect(frame).toContain("return a + b")
    expect(frame).not.toMatch(/write\s+hello\.py/)
  } finally {
    setup.renderer.destroy()
  }
})

test("unavailable provider rows notify instead of silently ignoring Enter", async () => {
  const store = readyStore()
  store.messages([])
  store.models({
    providers: [{ provider: "broken", models: [], error: "missing API key" }],
    roles: { main: "broken/model-a" },
  })
  store.openDialog({ type: "models" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("broken · unavailable")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(store.toasts().some((toast) => toast.text.includes("missing API key"))).toBe(true)
    expect(store.dialog()?.type).toBe("models")
  } finally {
    setup.renderer.destroy()
  }
})

test("an error event leaves a durable RunNotice without a duplicate toast", async () => {
  const store = readyStore()
  store.messages([
    {
      id: "answer",
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: true,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  store.running(true)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    ;(store as unknown as { handleEvent: (event: unknown) => void }).handleEvent({
      seq: 5,
      type: "error",
      data: { code: "provider_error", message: "stream broke uniquely" },
    })
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(store.runNotice()?.title).toBe("Run failed")
    expect(store.runNotice()?.text).toContain("stream broke uniquely")
    expect(frame).toContain("Run failed")
    expect(frame).toContain("stream broke uniquely")
    expect(store.toasts().some((toast) => toast.text === "stream broke uniquely")).toBe(false)
    expect(store.toasts()).toHaveLength(0)
  } finally {
    setup.renderer.destroy()
  }
})

test("connect dialog scrolls at short heights", async () => {
  const store = readyStore()
  store.messages([])
  store.auth({
    providers: Array.from({ length: 6 }, (_, index) => ({
      provider: `provider-${index + 1}`,
      api: "openai_chat",
      scheme: "bearer",
      env: `PROVIDER_${index + 1}_KEY`,
      env_set: false,
      file_set: false,
    })),
  })
  store.openDialog({ type: "connect" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 80,
    height: 12,
  })
  try {
    await setup.renderOnce()
    const body = setup.renderer.root.findDescendantById("dialog-body") as ScrollBoxRenderable
    expect(body).toBeDefined()
    await setup.mockMouse.scroll(body.x + 2, body.y + 1, "down")
    await setup.renderOnce()
    expect(body.scrollTop).toBeGreaterThan(0)
    body.scrollTo(0)
    await setup.renderOnce()
    setup.mockInput.pressKey("\x1b[6~")
    await setup.renderOnce()
    expect(body.scrollTop).toBeGreaterThan(0)
    expect(setup.captureCharFrame()).toContain("connect provider")
  } finally {
    setup.renderer.destroy()
  }
})

test("connect account rows are clickable and select the account", async () => {
  const store = readyStore()
  store.messages([])
  store.auth({
    providers: [
      {
        provider: "chatgpt",
        api: "openai_responses",
        scheme: "bearer",
        browser_login: true,
        browser_method: "chatgpt",
        env_set: false,
        file_set: false,
      },
    ],
  })
  const started: Array<[string, string | undefined]> = []
  store.chatGPTAccounts = async () => [
    { label: "Work", client_id: "work-id", active: true, connected: true },
    { label: "Personal", client_id: "personal-id", active: false, connected: false },
  ]
  store.startBrowserLogin = async (provider, clientId) => {
    started.push([provider, clientId])
    return { flow_id: "chat-flow", url: "https://auth.example.test" }
  }
  store.openDialog({ type: "connect" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEnter()
    await new Promise<void>((resolve) => setTimeout(resolve, 20))
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    expect(frame).toContain("ChatGPT accounts")
    expect(frame).toContain("Personal · signed out")
    const rows = frame.split("\n")
    const row = rows.findIndex((line) => line.includes("Personal · signed out"))
    expect(row).toBeGreaterThanOrEqual(0)
    const column = rows[row]?.indexOf("Personal") ?? -1
    expect(column).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.click(column + 1, row)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toMatch(/›\s*Personal/)
    expect(frame).not.toMatch(/›\s*Add a ChatGPT account/)
    setup.mockInput.pressEnter()
    await new Promise<void>((resolve) => setTimeout(resolve, 20))
    await setup.renderOnce()
    expect(started).toEqual([["chatgpt", "personal-id"]])
  } finally {
    setup.renderer.destroy()
  }
})

test("cost dialog and context summary share the rounded context percentage", async () => {
  const store = readyStore()
  store.contextState({ window: 100_000, tokens: 2_900, percent: 2.9 })
  store.openDialog({ type: "cost" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(store.contextSummary()).toBe("ctx 2.9k/100k 3%")
    const frame = setup.captureCharFrame()
    expect(frame).toContain("3%")
    expect(frame).not.toContain("2%")
  } finally {
    setup.renderer.destroy()
  }
})

test("next layout shows ChatGPT plan and evolution notices when width allows", async () => {
  const store = readyStore()
  store.session((current) => (current ? { ...current, model: "chatgpt/gpt-5" } : null))
  store.auth({
    providers: [
      {
        provider: "chatgpt",
        api: "openai_responses",
        scheme: "bearer",
        browser_method: "chatgpt",
        env_set: true,
        file_set: true,
      },
    ],
  })
  store.messages([
    {
      id: "u-next",
      role: "user",
      content: "Check footer notices",
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
  ])
  const setup = await testRender(() => <App store={store} initialize={false} layout="next" />, {
    width: 120,
    height: 32,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("ChatGPT plan")
    expect(frame).toContain("evo-0 idle")
  } finally {
    setup.renderer.destroy()
  }
})
