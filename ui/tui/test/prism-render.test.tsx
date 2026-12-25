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
    { kind: "code", language: "python", lines: ["print('hello')"], label: "py" },
    { kind: "code", language: "typescript", lines: ["const x = 42"], label: "ts" },
  ])
  const setup = await testRender(() => <MarkdownText content={source} streaming={false} />, {
    width: 100,
    height: 24,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("py")
    expect(frame).toContain("ts")
    expect(frame).not.toContain("python")
    expect(frame).not.toContain("typescript")
    expect(frame).toContain("print('hello')")
    expect(frame).toContain("const x = 42")
  } finally {
    setup.renderer.destroy()
  }
})

test("unlabeled fences show code and empty fences still render", async () => {
  ready()
  const content = "```\nplain\n```\n```py\n```"
  expect(markdownBlocks(classifyMarkdown(content))).toEqual([
    { kind: "code", language: "text", lines: ["plain"] },
    { kind: "code", language: "python", lines: [], label: "py" },
  ])
  const setup = await testRender(() => <MarkdownText content={content} streaming={false} />, {
    width: 80,
    height: 16,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("code")
    expect(frame).toContain("py")
    expect(frame).toContain("plain")
    expect(frame).toContain("0 lines")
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
