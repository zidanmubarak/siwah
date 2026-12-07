import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore, type UiMessage } from "../src/state"
import { resolveTheme } from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { MessageView } from "../src/ui/MessageView"

function readyStore() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", true))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

function message(overrides: Partial<UiMessage> = {}): UiMessage {
  return {
    id: "contrast",
    role: "user",
    content: "Refactor the authentication module.",
    reasoning: "",
    streaming: false,
    createdAt: "",
    toolCalls: [],
    diffs: [],
    reasoningOpen: false,
    ...overrides,
  }
}

for (const document of [false, true]) {
  test(`Contrast user surface in ${document ? "next" : "classic"} layout`, async () => {
    readyStore()
    const setup = await testRender(() => <MessageView message={message()} document={document} />, {
      width: 80,
      height: 24,
    })
    try {
      await setup.renderOnce()
      const frame = setup.captureCharFrame()
      expect(frame).toContain("›")
      expect(frame).toContain("Refactor the authentication module.")
      expect(setup.renderer.root.findDescendantById("user-surface-contrast")).toBeDefined()
    } finally {
      setup.renderer.destroy()
    }
  })
}

test("long prompts and image names remain visible at narrow widths", async () => {
  readyStore()
  const input = message({
    content: "Refactor module\nsecond line\nthird line\nfourth line\nfifth line",
    images: [{ id: "img1", name: "reference.png", mime: "image/png", data: "YWJj" }],
  })
  const setup = await testRender(() => <MessageView message={input} document />, {
    width: 44,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Refactor module")
    expect(frame).toContain("[pasted ~5 lines]")
    expect(frame).toContain("file")
    expect(frame).toContain("reference.png")
    expect(frame).not.toContain("fifth line")
  } finally {
    setup.renderer.destroy()
  }
})

test("assistant text remains a document without a user surface", async () => {
  readyStore()
  const input = message({ role: "assistant", content: "# Changes\n- Updated auth\nUse `verify`" })
  const setup = await testRender(() => <MessageView message={input} document />, {
    width: 80,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Changes")
    expect(frame).toContain("• Updated auth")
    expect(frame).toContain("verify")
    expect(setup.renderer.root.findDescendantById("user-surface-contrast")).toBeUndefined()
  } finally {
    setup.renderer.destroy()
  }
})
