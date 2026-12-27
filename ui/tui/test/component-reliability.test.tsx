import { expect, spyOn, test } from "bun:test"
import { mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import {
  type Renderable,
  RGBA,
  ScrollBoxRenderable,
  TextareaRenderable,
  TextRenderable,
} from "@opentui/core"
import { testRender } from "@opentui/solid"
import { createSignal } from "solid-js"

import { ApiError } from "../src/api/client"
import {
  type DialogState,
  type PromptImage,
  type ToolView,
  TuiStore,
  type UiMessage,
} from "../src/state"
import { overlayBackground, overlayBorderColor, resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { parseUnifiedDiff } from "../src/ui/DiffView"
import { MarkdownText } from "../src/ui/MarkdownText"
import { MessageView } from "../src/ui/MessageView"
import { PromptBox, type PromptHandle } from "../src/ui/PromptBox"
import { ToolCard } from "../src/ui/ToolCard"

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
  store.models({ providers: [], roles: { main: "mock/model-a" } })
  store.auth({
    providers: [
      {
        provider: "mock",
        api: "openai_chat",
        scheme: "bearer",
        env: "MOCK_KEY",
        env_set: false,
        file_set: false,
      },
    ],
  })
  store.session({
    id: "ses_demo",
    title: "Test",
    cwd: "D:/work/siwah",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    metadata: {},
    last_event_seq: 0,
  })
  store.connection("online")
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 20))

function message(overrides: Partial<UiMessage> = {}): UiMessage {
  return {
    id: "a1",
    role: "assistant",
    content: "",
    reasoning: "",
    streaming: false,
    createdAt: "2026-01-01T00:00:00Z",
    toolCalls: [],
    diffs: [],
    reasoningOpen: false,
    ...overrides,
  }
}

function tool(id: string, path = "same.py", name = "edit_file"): ToolView {
  return {
    id,
    name,
    summary: JSON.stringify({ path }),
    status: "ok",
    output: "",
    error: null,
    durationMs: 1,
  }
}

test("notebook edits identify their cells on one diff card each", async () => {
  const store = readyStore()
  const path = "demo.ipynb"
  const sample = message({
    toolCalls: [
      { ...tool("noop", path, "edit_notebook"), edited: false },
      { ...tool("first", path, "edit_notebook"), edited: true },
      { ...tool("second", path, "edit_notebook"), edited: true },
    ],
    diffs: [
      { path, patch: "@@ -1 +1 @@ cell 1 (markdown, id=intro)\n-before\n+after" },
      { path, patch: "@@ -1 +1 @@ cell 2 (code, id=train)\n-x = 1\n+x = 2" },
    ],
  })
  const setup = await testRender(() => <MessageView message={sample} />, { width: 100, height: 25 })
  try {
    store.toggleTool("first")
    store.toggleTool("second")
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("edit notebook cell 1 (markdown, id=intro) · demo.ipynb")
    expect(frame).toContain("edit notebook cell 2 (code, id=train) · demo.ipynb")
    expect(frame).toContain("x = 2")
  } finally {
    setup.renderer.destroy()
  }
})

function descendants(root: Renderable): Renderable[] {
  return root.getChildren().flatMap((child) => [child, ...descendants(child)])
}

function imageFile(): { dir: string; path: string } {
  const dir = mkdtempSync(join(tmpdir(), "siwah-component-"))
  const path = join(dir, "example.png")
  writeFileSync(path, Buffer.from("image fixture"))
  return { dir, path }
}

test("a visible connect dialog owns keys even with a pending permission", async () => {
  const store = readyStore()
  const decisions: string[] = []
  store.resolvePermission = async (decision) => {
    decisions.push(decision)
  }
  store.permission({
    requestId: "p1",
    tool: "bash",
    kind: "bash",
    preview: "do not run",
    choices: ["once", "deny"],
  })
  store.openDialog({ type: "connect" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    setup.mockInput.typeText("sad")
    await setup.renderOnce()
    expect(decisions).toEqual([])
    expect(store.permission()?.requestId).toBe("p1")
    expect(store.promptText()).toBe("")
    expect(setup.captureCharFrame()).toContain("Key: ***")
  } finally {
    setup.renderer.destroy()
  }
})

test("mixed instructions and image paths remain intact and do not leak into modal paste", async () => {
  const store = readyStore()
  const file = imageFile()
  let handle: PromptHandle | undefined
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx"
        onReady={(next) => {
          handle = next
        }}
        onChange={(next) => store.promptText(next)}
        onSubmit={() => false}
      />
    ),
    { width: 100, height: 15 },
  )
  try {
    await setup.renderOnce()
    const mixed = `Explain this screenshot carefully:\n${file.path}\nKeep the original layout.`
    await setup.mockInput.pasteBracketedText(mixed)
    await setup.renderOnce()
    expect(handle?.value()).toBe(mixed)
    expect(setup.captureCharFrame()).not.toContain("[Image 1]")
    store.openDialog({ type: "connect" })
    handle?.blur()
    await setup.mockInput.pasteBracketedText(file.path)
    await setup.renderOnce()
    await setup.renderOnce()
    expect(handle?.value()).toBe(mixed)
    expect(setup.captureCharFrame()).not.toContain("[Image 1]")
  } finally {
    setup.renderer.destroy()
    rmSync(file.dir, { recursive: true })
  }
})

test("removing an image preserves surrounding draft whitespace", async () => {
  const store = readyStore()
  const file = imageFile()
  let handle: PromptHandle | undefined
  let value = ""
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx"
        onReady={(next) => {
          handle = next
        }}
        onChange={(next) => {
          value = next
          store.promptText(next)
        }}
        onSubmit={() => false}
      />
    ),
    { width: 100, height: 15 },
  )
  try {
    await setup.renderOnce()
    await setup.mockInput.pasteBracketedText(file.path)
    await setup.renderOnce()
    const draft = "line 1\n\n    indented  two spaces\n[Image 1] tail"
    handle?.setText(draft)
    await setup.renderOnce()
    const remove = descendants(setup.renderer.root).find(
      (node) => node instanceof TextRenderable && node.plainText === "×",
    )
    if (!remove) throw new Error("Image remove control is missing")
    await setup.mockMouse.click(remove.x, remove.y)
    await setup.renderOnce()
    expect(value).toBe("line 1\n\n    indented  two spaces\ntail")
    expect(handle?.value()).toBe("line 1\n\n    indented  two spaces\ntail")
  } finally {
    setup.renderer.destroy()
    rmSync(file.dir, { recursive: true })
  }
})

test("prompt admission preserves rejected attachments and newer edits", async () => {
  readyStore()
  let handle: PromptHandle | undefined
  let decide: ((accepted: boolean) => void) | undefined
  const received: PromptImage[][] = []
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx"
        onReady={(next) => {
          handle = next
        }}
        onChange={() => {}}
        onSubmit={(_text, images) => {
          received.push(images)
          return new Promise<boolean>((resolve) => {
            decide = resolve
          })
        }}
      />
    ),
    { width: 100, height: 15 },
  )
  const file = imageFile()
  try {
    await setup.renderOnce()
    await setup.mockInput.pasteBracketedText(file.path)
    setup.mockInput.pressEnter()
    await settle()
    expect(handle?.value()).toContain("[Image 1]")
    decide?.(false)
    await settle()
    setup.mockInput.pressEnter()
    await settle()
    expect(received[1]).toHaveLength(1)
    handle?.setText("a newer draft")
    decide?.(true)
    await settle()
    expect(handle?.value()).toBe("a newer draft")
  } finally {
    setup.renderer.destroy()
    rmSync(file.dir, { recursive: true })
  }
})

for (const draft of ["plain draft", "/review main", "/init focus", "/custom args"]) {
  test(`failed or busy submission retains ${draft}`, async () => {
    const store = readyStore()
    store.initMemory = async () => {}
    store.runCustomCommand = async () => false
    const internals = store as unknown as { api: unknown; startStream: () => void }
    internals.api = {
      sendMessage: async () => {
        throw new ApiError("Not accepted", 409, "run_conflict")
      },
    }
    internals.startStream = () => {}
    const setup = await testRender(() => <App store={store} initialize={false} />, {
      width: 100,
      height: 32,
    })
    try {
      await setup.renderOnce()
      setup.mockInput.typeText(draft)
      setup.mockInput.pressEnter()
      await settle()
      expect(store.promptText()).toBe(draft)
      expect(store.messages()).toHaveLength(0)
      store.running(true)
      setup.mockInput.pressEnter()
      await settle()
      expect(store.promptText()).toBe(draft)
    } finally {
      setup.renderer.destroy()
    }
  })
}

test("changing the theme retains composer text and attachments", async () => {
  const store = readyStore()
  const file = imageFile()
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("keep my instructions ")
    await setup.mockInput.pasteBracketedText(file.path)
    const before = store.promptText()
    store.theme(resolveTheme("siwah-light", false))
    await setup.renderOnce()
    expect(store.promptText()).toBe(before)
    expect(setup.captureCharFrame()).toContain("keep my instructions")
    expect(setup.captureCharFrame()).toContain("[Image 1]")
    expect(setup.captureCharFrame()).toContain("example.png")
  } finally {
    setup.renderer.destroy()
    rmSync(file.dir, { recursive: true })
  }
})

test("markdown initially empty renders changing block kinds before message.end", async () => {
  readyStore()
  const [content, setContent] = createSignal("")
  const setup = await testRender(() => <MarkdownText content={content()} streaming />, {
    width: 80,
    height: 20,
  })
  try {
    await setup.renderOnce()
    for (const text of [
      "first streamed token",
      "# A streamed heading",
      "```py\nprint('live code')",
      "| Name | Value |\n|---|---|\n| streamed table | yes |",
      "plain text after table",
    ]) {
      setContent(text)
      await setup.renderOnce()
      const frame = setup.captureCharFrame()
      expect(frame).toContain(
        text.includes("streamed table")
          ? "streamed table"
          : text.includes("live code")
            ? "live code"
            : text.replace(/^# /, ""),
      )
    }
  } finally {
    setup.renderer.destroy()
  }
})

for (const name of ["bash", "read_file", "write_file"]) {
  for (const expanded of [false, true]) {
    test(`10,000-line ${name} output is bounded when expanded=${expanded}`, async () => {
      const store = readyStore()
      if (expanded) store.toggleTool("large")
      const large = {
        ...tool("large", "large.py", name),
        output: Array.from({ length: 10_000 }, (_, index) => `line_${index + 1}`).join("\n"),
      }
      const setup = await testRender(() => <ToolCard tool={large} />, {
        width: 80,
        height: 12,
      })
      try {
        await setup.renderOnce()
        const texts = descendants(setup.renderer.root).filter(
          (node) => node instanceof TextRenderable,
        )
        expect(texts.length).toBeLessThanOrEqual(3100)
        if (expanded) {
          expect(texts.some((node) => node.plainText.includes("9000 lines omitted"))).toBe(true)
        }
      } finally {
        setup.renderer.destroy()
      }
    })
  }
}

test("repeated edits bind different exact-path diffs once each", async () => {
  const store = readyStore()
  const setup = await testRender(
    () => (
      <MessageView
        message={message({
          toolCalls: [tool("first"), tool("second"), tool("other", "not-same.py")],
          diffs: [
            { path: "same.py", patch: "@@ -1 +1 @@\n-first_old\n+first_new" },
            { path: "same.py", patch: "@@ -1 +1 @@\n-second_old\n+second_new" },
            { path: "unmatched.py", patch: "@@ -1 +1 @@\n-third_old\n+third_new" },
          ],
        })}
      />
    ),
    { width: 100, height: 35 },
  )
  try {
    store.toggleTool("first")
    store.toggleTool("second")
    store.toggleTool("other")
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame.match(/first_new/g)).toHaveLength(1)
    expect(frame.match(/second_new/g)).toHaveLength(1)
    expect(frame.match(/third_new/g)).toHaveLength(1)
  } finally {
    setup.renderer.destroy()
  }
})

test("diff hunk lines starting with header markers remain changes", () => {
  expect(
    parseUnifiedDiff("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n--- old text\n+++ new text"),
  ).toEqual([
    { kind: "hunk", text: "@@ -1 +1 @@", oldNumber: null, newNumber: null },
    { kind: "remove", text: "-- old text", oldNumber: 1, newNumber: null },
    { kind: "add", text: "++ new text", oldNumber: null, newNumber: 1 },
  ])
})

test("long table cells keep all lines available after wrapping", async () => {
  readyStore()
  const setup = await testRender(
    () => (
      <MarkdownText
        content={`| Key | Description |\n|---|---|\n| key | ${"a long cell ".repeat(30)} END_CELL |`}
        streaming={false}
      />
    ),
    { width: 60, height: 30 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("END_CELL")
    expect(frame).not.toContain("…")
  } finally {
    setup.renderer.destroy()
  }
})

test("palette and history accept an interactive filter", async () => {
  const store = readyStore()
  store.history(["unrelated task", "find the needle in this history"])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressKey("p", { ctrl: true })
    setup.mockInput.typeText("review")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("⌕ review")
    expect(setup.captureCharFrame()).not.toContain("/connect")
    setup.mockInput.pressEscape()
    await settle()
    await setup.renderOnce()
    setup.mockInput.pressKey("r", { ctrl: true })
    setup.mockInput.typeText("needle")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("⌕ needle")
    setup.mockInput.pressEnter()
    await settle()
    expect(store.promptText()).toBe("find the needle in this history")
  } finally {
    setup.renderer.destroy()
  }
})

test("prompt chrome keeps context without duplicating session allowance", async () => {
  const store = readyStore()
  store.usage({
    input_tokens: 100,
    output_tokens: 10,
    reasoning_tokens: 0,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    allowance: 0.123456,
    cost: 0,
    list_cost: 0,
    steps: 1,
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("ctx")
    expect(setup.captureCharFrame()).not.toContain("$0.123456")
  } finally {
    setup.renderer.destroy()
  }
})

test("the changes panel opens a net patch at 60 columns", async () => {
  const store = readyStore()
  const requested: (string | undefined)[] = []
  store.reviewChanges = async (_scope, _checkpoint, path) => {
    requested.push(path)
    return {
      scope: "turn",
      available: true,
      truncated: false,
      files: [
        {
          path: "example.py",
          status: "M",
          truncated: false,
          patch: path
            ? "--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-old text\n+new text\n"
            : "",
        },
      ],
    }
  }
  store.openDialog({ type: "changes", scope: "turn" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 60,
    height: 28,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("example.py")
    expect(requested).toEqual([undefined])
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("new text")
    expect(requested).toEqual([undefined, "example.py"])
    setup.mockInput.pressEscape()
    await settle()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("latest turn changes")
  } finally {
    setup.renderer.destroy()
  }
})

test("switching draft targets restores the cursor and image attachments", async () => {
  const store = readyStore()
  const image = imageFile()
  const received: PromptImage[][] = []
  store.draftTarget({ id: "a", carry: false })
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx"
        onReady={() => {}}
        onChange={(next) => store.promptText(next)}
        onSubmit={(_text, images) => {
          received.push(images)
          return false
        }}
      />
    ),
    { width: 100, height: 15 },
  )
  try {
    await setup.renderOnce()
    await setup.mockInput.pasteBracketedText(image.path)
    await setup.renderOnce()
    const draft = store.promptText()
    expect(draft).toContain("[Image 1]")
    const input = descendants(setup.renderer.root).find(
      (node): node is TextareaRenderable => node instanceof TextareaRenderable,
    )
    if (!input) throw new Error("Composer did not mount")
    input.cursorOffset = 2
    store.promptText("draft for b")
    store.draftTarget({ id: "b", carry: false })
    await setup.renderOnce()
    setup.mockInput.pressEnter()
    await settle()
    expect(received.at(-1)).toEqual([])
    store.promptText(draft)
    store.draftTarget({ id: "a", carry: false })
    await setup.renderOnce()
    expect(input.cursorOffset).toBe(2)
    setup.mockInput.pressEnter()
    await settle()
    expect(received.at(-1)).toHaveLength(1)
  } finally {
    setup.renderer.destroy()
    rmSync(image.dir, { recursive: true })
  }
})

test("pending inputs return a queued prompt and its image to the composer", async () => {
  const store = readyStore()
  store.queuedPrompts([{ id: "queued_1", text: "Use [Image 1]", attachmentCount: 1 }])
  const attachment = { mime: "image/png", name: "fixture.png", data: "aW1hZ2U=" }
  const removed: string[] = []
  const sent: unknown[] = []
  const internals = store as unknown as { api: unknown }
  internals.api = {
    removeQueuedPrompt: async (_sessionId: string, id: string) => {
      removed.push(id)
      return { id, content: "Use [Image 1]", attachments: [attachment] }
    },
    sendMessage: async (_sessionId: string, text: string, images: unknown) => {
      sent.push({ text, images })
      return { status: "running", run_id: "new_run" }
    },
  }
  store.running(true)
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("/pending")
    setup.mockInput.pressEnter()
    await settle()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("pending inputs")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Return to editor")
    setup.mockInput.pressEnter()
    await settle()
    await setup.renderOnce()
    expect(removed).toEqual(["queued_1"])
    expect(store.dialog()).toBeNull()
    expect(store.promptText()).toBe("Use [Image 1]")
    expect(setup.captureCharFrame()).toContain("fixture.png")
    setup.mockInput.pressEnter()
    await settle()
    expect(sent).toEqual([])
    expect(store.promptText()).toBe("Use [Image 1]")
    expect(setup.captureCharFrame()).toContain("fixture.png")
  } finally {
    setup.renderer.destroy()
  }
})

test("pending inputs can resubmit an unapplied correction explicitly", async () => {
  const store = readyStore()
  const content = "Use the other fixture."
  store.messages([
    {
      id: "late",
      role: "user",
      content,
      reasoning: "",
      streaming: false,
      createdAt: "2026-01-01T00:00:00Z",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
      unapplied: true,
    },
  ])
  const submitted: string[] = []
  const resolved: string[] = []
  store.sendPrompt = async (prompt) => {
    submitted.push(prompt)
    return true
  }
  store.resolveCorrection = async (id) => {
    resolved.push(id)
    return true
  }
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 85,
    height: 29,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Correction not applied")
    store.openDialog({ type: "pending" })
    await setup.renderOnce()
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Send as follow-up")
    expect(submitted).toEqual([])
    setup.mockInput.pressArrow("down")
    setup.mockInput.pressEnter()
    await settle()
    expect(submitted).toEqual([content])
    expect(resolved).toEqual(["late"])
    expect(store.dialog()).toBeNull()
  } finally {
    setup.renderer.destroy()
  }
})

test("transcript search finds tool output and paths, then jumps to the selected message", async () => {
  const store = readyStore()
  store.messages([
    message({ id: "first", content: "The parser is ready." }),
    message({ id: "second", diffs: [{ path: "src/parser.ts", patch: "" }] }),
    message({
      id: "third",
      toolCalls: [
        {
          id: "tool-search",
          name: "bash",
          summary: "run tests",
          status: "error",
          output: "Test failed: parser expected token",
          error: null,
          durationMs: 10,
        },
      ],
    }),
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 75,
    height: 28,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("/find parser")
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("find in session")
    expect(frame).toContain("1/3")
    setup.mockInput.pressArrow("down")
    setup.mockInput.pressArrow("down")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("3/3")
    expect(setup.captureCharFrame()).toContain("parser expected token")
    const transcript = descendants(setup.renderer.root).find((node) => node.id === "transcript")
    if (!(transcript instanceof ScrollBoxRenderable)) throw new Error("Transcript not mounted")
    const jump = spyOn(transcript, "scrollChildIntoView")
    setup.mockInput.pressEnter()
    await settle()
    expect(jump).toHaveBeenCalledWith("msg-third", { align: "start" })
    expect(store.dialog()).toBeNull()
  } finally {
    setup.renderer.destroy()
  }
})

for (const width of [60, 90, 120]) {
  for (const theme of ["siwah-dark", "siwah-light", "mono"] as const) {
    test(`redesigned session preserves draft and access to tools and permission at ${width} columns in ${theme}`, async () => {
      const store = readyStore()
      store.theme(resolveTheme(theme, false))
      store.messages([
        message({ id: "request", role: "user", content: "Review the parser." }),
        message({
          id: "answer",
          content: "## Findings\n\nThe parser needs a guard.",
          toolCalls: [{ ...tool("read", "parser.ts", "read_file"), output: "const parser = 1" }],
        }),
      ])
      const setup = await testRender(() => <App store={store} initialize={false} />, {
        width,
        height: 32,
      })
      try {
        await setup.renderOnce()
        const frame = setup.captureCharFrame()
        expect(frame).toContain("Review the parser.")
        expect(frame).not.toContain("You")
        expect(frame).toMatch(/●\s+read\s/)
        expect(frame).not.toContain("const parser = 1")
        expect(frame).not.toContain("enter send · shift+enter newline")
        setup.mockInput.typeText("Keep this")
        setup.mockInput.pressKey("n", { ctrl: true })
        setup.mockInput.typeText("draft")
        store.running(true)
        await setup.renderOnce()
        expect(setup.captureCharFrame()).not.toContain("enter queue")
        store.permission({
          requestId: "matrix-permission",
          tool: "bash",
          kind: "shell",
          preview: "$ pytest -q",
          choices: ["once", "session", "always", "deny"],
        })
        await setup.renderOnce()
        const waiting = setup.captureCharFrame()
        expect(waiting).toContain("permission required")
        expect(waiting).toContain("[v] view full")
        setup.mockInput.pressKey("v")
        await setup.renderOnce()
        expect(setup.captureCharFrame()).toContain("$ pytest -q")
        setup.mockInput.pressEscape()
        await settle()
        await settle()
        expect(store.dialog()).toBeNull()
        store.permission(null)
        await setup.renderOnce()
        expect(store.promptText()).toBe("Keep this\ndraft")
        expect(setup.captureCharFrame()).not.toContain("enter queue")
      } finally {
        setup.renderer.destroy()
      }
    })
  }
}

test("theme picker previews the highlighted palette without applying it", async () => {
  const store = readyStore()
  const picked: string[] = []
  store.setTheme = (name) => {
    picked.push(name)
  }
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 60,
    height: 22,
  })
  try {
    store.openDialog({ type: "theme" })
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Focused prompt")
    setup.mockInput.pressArrow("down")
    await setup.renderOnce()
    expect(picked).toEqual([])
    expect(setup.captureCharFrame()).toContain("+ Added")
    setup.mockInput.pressEnter()
    expect(picked).toEqual(["siwah-light"])
    expect(store.dialog()).toBeNull()
  } finally {
    setup.renderer.destroy()
  }
})

test("a long single-line tool error remains expandable", async () => {
  const store = readyStore()
  const error = `parser failed: ${"detail ".repeat(16)}TAIL_MARKER`
  store.messages([
    message({
      id: "failure",
      toolCalls: [{ ...tool("error-tool", "parser.ts", "read_file"), status: "error", error }],
    }),
  ])
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  try {
    await setup.renderOnce()
    const before = setup.captureCharFrame()
    const row = before.split("\n").findIndex((line) => line.includes("parser.ts"))
    expect(row).toBeGreaterThanOrEqual(0)
    expect(before).not.toContain("TAIL_MARKER")
    await setup.mockMouse.click(10, row)
    expect(store.isToolExpanded("error-tool")).toBe(true)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("TAIL_MARKER")
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded read_file strips backend line numbers to a single gutter", async () => {
  const store = readyStore()
  store.toggleTool("read-num")
  const setup = await testRender(
    () => (
      <ToolCard
        tool={{
          ...tool("read-num", "math.py", "read_file"),
          summary: "math.py",
          output: "   41  def add(a, b):\n   42      return a - b",
          status: "ok",
          durationMs: 2,
        }}
      />
    ),
    { width: 80, height: 20 },
  )
  try {
    await setup.renderOnce()
    const lines = setup.captureCharFrame().split("\n")
    expect(lines.some((line) => line.includes("41"))).toBe(true)
    const firstRow = lines.find((line) => line.includes("def add(a, b):")) ?? ""
    expect(firstRow).not.toContain("41  def add")
    expect(firstRow.match(/41/g)?.length ?? 0).toBe(1)
    const secondRow = lines.find((line) => line.includes("return a - b")) ?? ""
    expect(secondRow).not.toContain("42      return")
    expect(secondRow.match(/42/g)?.length ?? 0).toBe(1)
  } finally {
    setup.renderer.destroy()
  }
})

test("failed tool cards show a duplicated error and output once", async () => {
  const store = readyStore()
  store.toggleTool("fail-dup")
  const setup = await testRender(
    () => (
      <ToolCard
        tool={{
          ...tool("fail-dup", "boom.py", "read_file"),
          summary: "boom.py",
          status: "error",
          output: "assertion failed",
          error: "assertion failed",
          durationMs: 3,
        }}
      />
    ),
    { width: 80, height: 20 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame.match(/assertion failed/g)?.length ?? 0).toBe(1)
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded tool panels align flush with the tool header", async () => {
  const store = readyStore()
  store.toggleTool("align")
  const setup = await testRender(
    () => (
      <ToolCard
        tool={{
          ...tool("align", "out.txt", "bash"),
          summary: "$ printf 'first\\nsecond'",
          output: "first\nsecond",
          status: "ok",
          durationMs: 2,
        }}
      />
    ),
    { width: 80, height: 20 },
  )
  try {
    await setup.renderOnce()
    const header = setup.renderer.root.findDescendantById("tool-header-align")
    const output = setup.renderer.root.findDescendantById("tool-output-align")
    if (!header || !output) throw new Error("Missing expanded tool panels")
    expect(output.x).toBe(header.x)
    expect(output.width).toBe(header.width)
    const command = setup.renderer.root.findDescendantById("tool-command-align")
    if (!command) throw new Error("Missing expanded command panel")
    expect(command.x).toBe(header.x)
    expect(command.width).toBe(header.width)
  } finally {
    setup.renderer.destroy()
  }
})

test("JSON tool output renders as a pretty-printed code block with copy support", async () => {
  const store = readyStore()
  store.toggleTool("json")
  const setup = await testRender(
    () => (
      <ToolCard
        tool={{
          ...tool("json", "config.json", "bash"),
          summary: JSON.stringify({ command: "cat config.json" }),
          output: '{"b":2,"a":[1,true]}',
          status: "ok",
          durationMs: 8,
        }}
      />
    ),
    { width: 80, height: 20 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("output · json · 7 lines")
    expect(frame).toContain('"b": 2,')
    expect(frame).toContain('"a": [')
    expect(frame).toContain("true")
    expect(frame).toContain("copy")
  } finally {
    setup.renderer.destroy()
  }
})

test("tool cards sanitize escapes in summaries, errors and expanded output", async () => {
  const store = readyStore()
  store.toggleTool("ansi")
  const setup = await testRender(
    () => (
      <ToolCard
        tool={{
          id: "ansi",
          name: "bash",
          summary: JSON.stringify({ command: "\x1b[31mecho safe\x1b[0m" }),
          output: "\x1b[32mvisible output\x1b[0m",
          status: "error",
          error: "\x1b[31mvisible failure\x1b[0m",
          durationMs: 4,
        }}
      />
    ),
    { width: 80, height: 16 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("echo safe")
    expect(frame).toContain("visible output")
    expect(frame).toContain("visible failure")
    expect(frame).not.toContain("[31m")
    expect(frame).not.toContain("[32m")
    const texts = descendants(setup.renderer.root).filter((node) => node instanceof TextRenderable)
    expect(texts.every((node) => !node.plainText.includes("\x1b"))).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("session dialog reflects an active permission wait", async () => {
  const store = readyStore()
  const active = store.session()
  if (!active) throw new Error("Ready store is missing its session")
  store.sessions([active])
  store.permission({
    requestId: "session-wait",
    tool: "bash",
    kind: "shell",
    preview: "$ pytest -q",
    choices: ["once", "deny"],
  })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 90,
    height: 28,
  })
  try {
    store.openDialog({ type: "sessions" })
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Waiting for permission")
    store.permission(null)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain("Waiting for permission")
  } finally {
    setup.renderer.destroy()
  }
})

test("windowed list dialogs wheel-navigate, show their range, and render detail once", async () => {
  const store = readyStore()
  store.history(
    Array.from({ length: 20 }, (_, index) => `entry-${String(index + 1).padStart(2, "0")}`),
  )
  store.openDialog({ type: "history" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 80,
    height: 18,
  })
  try {
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    expect(frame).toContain("entry-01")
    expect(frame).toContain("1/20 [1-4]")
    expect(frame).toContain("wheel")
    expect(frame.match(/prompt 1\b/g)).toHaveLength(1)
    const list = setup.renderer.root.findDescendantById("list-dialog")
    if (!list) throw new Error("List dialog body is missing")
    for (let step = 0; step < 3; step += 1) {
      await setup.mockMouse.scroll(list.x + 2, list.y + 1, "down")
      await setup.renderOnce()
    }
    frame = setup.captureCharFrame()
    expect(frame).toContain("4/20 [2-5]")
    expect(frame).not.toContain("entry-01")
    expect(frame).toContain("entry-05")
    expect(frame.match(/prompt 4\b/g)).toHaveLength(1)
    await setup.mockMouse.scroll(list.x + 2, list.y + 1, "up")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("3/20 [1-4]")
  } finally {
    setup.renderer.destroy()
  }
})

test("nested list dialog header close returns to the parent list", async () => {
  const store = readyStore()
  store.messages([
    message({ id: "u1", role: "user", content: "first question" }),
    message({ id: "u2", role: "user", content: "second question" }),
  ])
  store.openDialog({ type: "turns" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 80,
    height: 24,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEnter()
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Jump to this chat")
    const close = descendants(setup.renderer.root).find(
      (node) => node instanceof TextRenderable && node.plainText === "esc ×",
    )
    if (!close) throw new Error("Nested dialog header close is missing")
    await setup.mockMouse.click(close.x + 1, close.y)
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(store.dialog()?.type).toBe("turns")
    expect(frame).not.toContain("Jump to this chat")
    expect(frame).toContain("Turn 2:")
  } finally {
    setup.renderer.destroy()
  }
})

test("changes detail modal shows a back hint and header close returns to the file list", async () => {
  const store = readyStore()
  store.reviewChanges = async (_scope, _checkpoint, path) => ({
    scope: "turn",
    available: true,
    truncated: false,
    files: [
      {
        path: "example.py",
        status: "M",
        truncated: false,
        patch: path
          ? "--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-old text\n+new text\n"
          : "",
      },
    ],
  })
  store.openDialog({ type: "changes", scope: "turn" })
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 80,
    height: 28,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressEnter()
    await settle()
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    expect(frame).toContain("new text")
    expect(frame).toContain("Esc back")
    const close = descendants(setup.renderer.root).find(
      (node) => node instanceof TextRenderable && node.plainText === "esc ×",
    )
    if (!close) throw new Error("Changes detail header close is missing")
    await setup.mockMouse.click(close.x + 1, close.y)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(store.dialog()?.type).toBe("changes")
    expect(frame).toContain("latest turn changes")
    expect(frame).not.toContain("new text")
  } finally {
    setup.renderer.destroy()
  }
})

function relativeLuminance(hex: string): number {
  const value = hex.replace("#", "")
  const full =
    value.length === 3
      ? value
          .split("")
          .map((part) => `${part}${part}`)
          .join("")
      : value
  const channels = [0, 2, 4].map((offset) => {
    const channel = Number.parseInt(full.slice(offset, offset + 2), 16) / 255
    return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * (channels[0] ?? 0) + 0.7152 * (channels[1] ?? 0) + 0.0722 * (channels[2] ?? 0)
}

function contrastRatio(first: string, second: string): number {
  const a = relativeLuminance(first)
  const b = relativeLuminance(second)
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}

for (const themeName of ["mono", "terminal-native", "siwah-dark"] as const) {
  test(`modal renders a visible high-contrast border in ${themeName}`, async () => {
    const store = readyStore()
    const theme = resolveTheme(themeName, false)
    store.theme(theme)
    store.openDialog({ type: "help" })
    const setup = await testRender(() => <App store={store} initialize={false} />, {
      width: 80,
      height: 24,
    })
    try {
      await setup.renderOnce()
      const modal = setup.renderer.root.findDescendantById("zen-float")
      if (!modal) throw new Error("Modal surface is missing")
      const rows = setup.captureCharFrame().split("\n")
      expect(rows[modal.y]?.[modal.x]).toMatch(/[╭┌]/)
      expect(rows[modal.y]?.[modal.x + modal.width - 1]).toMatch(/[╮┐]/)
      expect(rows[modal.y + modal.height - 1]?.[modal.x]).toMatch(/[╰└]/)
      expect(rows[modal.y + 1]?.[modal.x]).toMatch(/[│|]/)
      const border = overlayBorderColor(theme)
      const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
      const borderSpan = spans.find((span) => /[╭┌]/.test(span.text))
      expect(borderSpan).toBeDefined()
      expect(borderSpan?.fg.equals(RGBA.fromHex(border))).toBe(true)
      const surface = overlayBackground(theme)
      if (surface) {
        expect(contrastRatio(border, surface)).toBeGreaterThanOrEqual(3)
      } else {
        expect(contrastRatio(border, "#000000")).toBeGreaterThanOrEqual(3)
        expect(contrastRatio(border, "#ffffff")).toBeGreaterThanOrEqual(3)
      }
    } finally {
      setup.renderer.destroy()
    }
  })
}

test("failed learning, skill, and memory loads render error states with retry", async () => {
  const cases: Array<{
    dialog: NonNullable<DialogState>
    apiKey: "learning" | "skill" | "memory"
    error: string
    success: unknown
    afterRetry: string
  }> = [
    {
      dialog: { type: "learned" },
      apiKey: "learning",
      error: "learning load failed",
      success: { skills: [], lessons: [] },
      afterRetry: "0 skills",
    },
    {
      dialog: { type: "skill", name: "deploy" },
      apiKey: "skill",
      error: "skill load failed",
      success: {
        name: "deploy",
        description: "Deploy safely",
        content: "Run checks before deploying.",
      },
      afterRetry: "Run checks before deploying.",
    },
    {
      dialog: { type: "memory" },
      apiKey: "memory",
      error: "memory load failed",
      success: {
        user: { path: "user.md", content: "prefers small diffs" },
        project: { path: "project.md", content: "keep tests green" },
        quick: { path: "quick.md", content: "" },
      },
      afterRetry: "prefers small diffs",
    },
  ]
  for (const item of cases) {
    const store = readyStore()
    let fail = true
    Object.assign(store, {
      api: {
        [item.apiKey]: async () => {
          if (fail) throw new Error(item.error)
          return item.success
        },
      },
    })
    store.openDialog(item.dialog)
    const setup = await testRender(() => <App store={store} initialize={false} />, {
      width: 100,
      height: 30,
    })
    try {
      await setup.renderOnce()
      await settle()
      await setup.renderOnce()
      store.clearToasts()
      await setup.renderOnce()
      let frame = setup.captureCharFrame()
      expect(frame).toContain(item.error)
      expect(frame).not.toContain("Loading")
      expect(frame).toContain("retry")
      fail = false
      setup.mockInput.pressKey("r")
      await settle()
      await setup.renderOnce()
      frame = setup.captureCharFrame()
      expect(frame).not.toContain(item.error)
      expect(frame).toContain(item.afterRetry)
    } finally {
      setup.renderer.destroy()
    }
  }
})

test("inline completion menus respond to the mouse wheel with a window cue", async () => {
  const store = readyStore()
  store.files(
    Array.from({ length: 20 }, (_, index) => `file-${String(index + 1).padStart(2, "0")}.ts`),
  )
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 80,
    height: 20,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("@")
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    expect(frame).toContain("workspace files")
    expect(frame).toContain("1/12 [1-5]")
    const menu = setup.renderer.root.findDescendantById("inline-menu")
    if (!menu) throw new Error("Inline menu is missing")
    await setup.mockMouse.scroll(menu.x + 2, menu.y + 1, "down")
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toContain("2/12 [1-5]")
  } finally {
    setup.renderer.destroy()
  }
})

test("command palette mouse wheel moves selection with a window cue", async () => {
  const store = readyStore()
  const setup = await testRender(() => <App store={store} initialize={false} />, {
    width: 80,
    height: 18,
  })
  try {
    await setup.renderOnce()
    setup.mockInput.pressKey("p", { ctrl: true })
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    expect(frame).toMatch(/1\/\d+ \[1-\d+\]/)
    const menu = setup.renderer.root.findDescendantById("dock-palette-menu")
    if (!menu) throw new Error("Dock palette menu is missing")
    await setup.mockMouse.scroll(menu.x + 2, menu.y + 1, "down")
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toMatch(/2\/\d+ \[1-\d+\]/)
  } finally {
    setup.renderer.destroy()
  }
})
