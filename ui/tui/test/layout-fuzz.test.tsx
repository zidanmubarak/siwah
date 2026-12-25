import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"

import { TuiStore, type UiMessage } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"

function store(): TuiStore {
  const value = new TuiStore()
  value.theme(resolveTheme("siwah-dark", false))
  value.models({ providers: [], roles: { main: "mock/model-a" } })
  value.auth({ providers: [] })
  value.connection("online")
  value.sessions(
    Array.from({ length: 8 }, (_, index) => ({
      id: `ses_${index}`,
      title: `Session ${index} ${"long title ".repeat(3)}`,
      cwd: "D:/work/siwah",
      model: "mock/model-a",
      mode: "build",
      status: index === 2 ? "running" : "idle",
      created_at: "",
      updated_at: "",
      metadata: index === 2 ? { waiting_permission: true } : {},
      last_event_seq: 0,
    })),
  )
  value.session(value.sessions()[0] ?? null)
  return value
}

function messages(): UiMessage[] {
  return [
    {
      id: "u1",
      role: "user",
      content: `Please inspect ${"a/very/long/path/".repeat(10)}file.py and explain the behavior.`,
      reasoning: "",
      streaming: false,
      createdAt: "",
      toolCalls: [],
      diffs: [],
      reasoningOpen: false,
    },
    {
      id: "a1",
      role: "assistant",
      content: `I found a problem.\n\n${"unbroken-token-".repeat(40)}\n\n| a | b |\n|---|---|\n| 1 | 2 |`,
      reasoning: "thinking ".repeat(80),
      streaming: false,
      createdAt: "",
      toolCalls: [
        {
          id: "call_1",
          name: "read_file",
          summary: "{'path': 'file.py'}",
          status: "ok",
          output: "line ".repeat(200),
          error: null,
          durationMs: 12,
        },
      ],
      diffs: [
        {
          path: "file.py",
          patch: "--- a/file.py\n+++ b/file.py\n@@ -1 +1 @@\n-old\n+new\n",
        },
      ],
      reasoningOpen: true,
    },
  ]
}

test("layout fuzz matrix keeps frames bounded and defined", async () => {
  for (const width of [40, 60, 80, 100, 120, 160]) {
    for (const height of [10, 16, 24, 36, 50]) {
      const value = store()
      value.messages(messages())
      value.todos(
        Array.from({ length: 12 }, (_, index) => ({
          id: `todo-${index}`,
          content: `Task ${index} ${"detail ".repeat(8)}`,
          status: index < 5 ? "done" : "in_progress",
        })),
      )
      const setup = await testRender(() => <App store={value} initialize={false} />, {
        width,
        height,
      })
      try {
        await setup.renderOnce()
        const frame = setup.captureCharFrame()
        const lines = frame.replace(/\n$/, "").split("\n")
        expect(frame).not.toContain("undefined")
        expect(frame).not.toContain("NaN")
        for (const line of lines) {
          expect(Bun.stringWidth(line)).toBeLessThanOrEqual(width)
        }
        expect(lines.length).toBeLessThanOrEqual(height)
        expect(frame).toContain("build")
      } finally {
        setup.renderer.destroy()
      }
    }
  }
}, 15_000)

test("extreme dialogs, questions, and long labels stay bounded", async () => {
  const variants: Array<(value: TuiStore) => void> = [
    (value) =>
      value.permission({
        requestId: "perm_1",
        tool: "bash",
        kind: "bash",
        preview: `$ ${"very-long-command ".repeat(40)}`,
        choices: ["once", "session", "always", "deny"],
      }),
    (value) =>
      value.question({
        sessionId: "ses_0",
        request_id: "q_1",
        question: `Which approach should I take? ${"detail ".repeat(30)}`,
        options: Array.from({ length: 24 }, (_, index) => ({
          label: `Option ${index} ${"wide-label ".repeat(4)}`,
          description: `Description ${index} ${"more ".repeat(12)}`,
        })),
        multiple: false,
        allow_custom: true,
      }),
    (value) => value.openDialog({ type: "theme" }),
    (value) => value.openDialog({ type: "models" }),
    (value) => {
      value.auth({
        providers: Array.from({ length: 5 }, (_, index) => ({
          provider: `provider-${index + 1}`,
          api: "openai_chat",
          scheme: "bearer",
          env: `PROVIDER_${index + 1}_KEY`,
          env_set: false,
          file_set: false,
        })),
      })
      value.openDialog({ type: "connect" })
    },
    (value) => value.openDialog({ type: "learned" }),
    (value) => value.openDialog({ type: "sessions" }),
    (value) => value.openDialog({ type: "export", format: "markdown" }),
    (value) => value.openDialog({ type: "find", query: "needle" }),
    (value) => value.openDialog({ type: "help" }),
    (value) => {
      value.session({
        ...(value.session() as NonNullable<ReturnType<TuiStore["session"]>>),
        cwd: `C:/${"very/long/workspace/path/".repeat(20)}`,
        title: `Tab ${"wide 🧪 ".repeat(30)}`,
      })
      value.models({
        providers: [
          {
            provider: "mock",
            models: [
              {
                id: `model-${"x".repeat(80)}`,
                name: `Model ${"long ".repeat(20)}`,
                context_window: 100_000,
                max_output: 8_000,
                supports_tools: true,
                supports_reasoning: true,
                native_api: "openai_chat",
              },
            ],
          },
        ],
        roles: { main: `mock/model-${"x".repeat(80)}` },
      })
    },
  ]
  for (const variant of variants) {
    for (const width of [40, 60, 100]) {
      for (const height of [8, 10, 24]) {
        const value = store()
        value.messages(messages())
        variant(value)
        const setup = await testRender(() => <App store={value} initialize={false} />, {
          width,
          height,
        })
        try {
          await setup.renderOnce()
          const frame = setup.captureCharFrame()
          const lines = frame.replace(/\n$/, "").split("\n")
          expect(frame).not.toContain("undefined")
          expect(frame).not.toContain("NaN")
          for (const line of lines) {
            expect(Bun.stringWidth(line)).toBeLessThanOrEqual(width)
          }
        } finally {
          setup.renderer.destroy()
        }
      }
    }
  }
}, 20_000)
