import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { createSignal } from "solid-js"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { classifyMarkdown, MarkdownText, markdownBlocks } from "../src/ui/MarkdownText"

function ready() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", true))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

test("adjacent fenced blocks retain language and render independently", async () => {
  ready()
  const source = "```py\nprint('hello')\n```\n```ts\nconst x = 42\n```"
  expect(markdownBlocks(classifyMarkdown(source))).toEqual([
    { kind: "code", language: "python", lines: ["print('hello')"] },
    { kind: "code", language: "typescript", lines: ["const x = 42"] },
  ])
  const setup = await testRender(() => <MarkdownText content={source} streaming={false} />, {
    width: 100,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("python")
    expect(frame).toContain("typescript")
    expect(frame).toContain("print('hello')")
    expect(frame).toContain("const x = 42")
  } finally {
    setup.renderer.destroy()
  }
})

test("an incomplete fenced block updates as streaming continues", async () => {
  ready()
  const [source, setSource] = createSignal("```ts\nconst x =")
  const setup = await testRender(() => <MarkdownText content={source()} streaming={true} />, {
    width: 80,
    height: 20,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("const x =")
    setSource("```ts\nconst x = 42\n```")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("const x = 42")
  } finally {
    setup.renderer.destroy()
  }
})
