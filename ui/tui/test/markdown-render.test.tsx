import { expect, test } from "bun:test"
import { RGBA, TextAttributes } from "@opentui/core"
import { testRender } from "@opentui/solid"
import { createSignal } from "solid-js"
import { TuiStore } from "../src/state"
import { resolveTheme, type ThemeColor } from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { MarkdownText } from "../src/ui/MarkdownText"

function concrete(value: ThemeColor, label: string): string {
  if (typeof value !== "string") throw new Error(`expected concrete ${label}`)
  return value
}

function ready() {
  const store = new TuiStore()
  const theme = resolveTheme("siwah-dark", false)
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  return theme
}

test("inline emphasis uses real text attributes and links show only their label", async () => {
  const theme = ready()
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText
          content={"plain **bold** *it* ***bi*** ~~strike~~ [link](https://e.test)"}
          streaming={false}
        />
      </box>
    ),
    { width: 90, height: 12 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("plain bold it bi strike link")
    expect(frame).not.toContain("**")
    expect(frame).not.toContain("~~")
    expect(frame).not.toContain("(https://e.test)")
    expect(frame).not.toContain("[link]")

    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const bold = spans.find((span) => span.text === "bold")
    const italic = spans.find((span) => span.text === "it")
    const both = spans.find((span) => span.text === "bi")
    const strike = spans.find((span) => span.text === "strike")
    const link = spans.find((span) => span.text === "link")
    if (!bold || !italic || !both || !strike || !link) throw new Error("missing inline spans")

    expect(bold.attributes & TextAttributes.BOLD).toBe(TextAttributes.BOLD)
    expect(bold.attributes & TextAttributes.ITALIC).toBe(0)
    expect(italic.attributes & TextAttributes.ITALIC).toBe(TextAttributes.ITALIC)
    expect(italic.attributes & TextAttributes.BOLD).toBe(0)
    expect(both.attributes & TextAttributes.BOLD).toBe(TextAttributes.BOLD)
    expect(both.attributes & TextAttributes.ITALIC).toBe(TextAttributes.ITALIC)
    expect(strike.attributes & TextAttributes.STRIKETHROUGH).toBe(TextAttributes.STRIKETHROUGH)
    expect(strike.fg.equals(RGBA.fromHex(concrete(theme.markdownQuote, "markdownQuote")))).toBe(
      true,
    )
    expect(link.attributes & TextAttributes.UNDERLINE).toBe(TextAttributes.UNDERLINE)
    expect(link.fg.equals(RGBA.fromHex(concrete(theme.markdownLink, "markdownLink")))).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("heading emphasis inherits heading color and links render their label", async () => {
  const theme = ready()
  const headingColor = concrete(theme.markdownHeading, "markdownHeading")
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText
          content={"# Heading with **bold** and `code` and [label](https://e.test/docs)"}
          streaming={false}
        />
      </box>
    ),
    { width: 90, height: 12 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Heading with bold and code and label")
    expect(frame).not.toContain("https://e.test")
    expect(frame).not.toContain("**")

    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const heading = spans.find((span) => span.text.includes("Heading with"))
    const bold = spans.find((span) => span.text.includes("bold"))
    const code = spans.find((span) => span.text === "code")
    const link = spans.find((span) => span.text === "label")
    if (!heading || !bold || !code || !link) throw new Error("missing heading spans")

    expect(heading.fg.equals(RGBA.fromHex(headingColor))).toBe(true)
    expect(bold.fg.equals(RGBA.fromHex(headingColor))).toBe(true)
    expect(bold.attributes & TextAttributes.BOLD).toBe(TextAttributes.BOLD)
    expect(code.fg.equals(RGBA.fromHex(concrete(theme.markdownCode, "markdownCode")))).toBe(true)
    expect(link.fg.equals(RGBA.fromHex(concrete(theme.markdownLink, "markdownLink")))).toBe(true)
    expect(link.attributes & TextAttributes.UNDERLINE).toBe(TextAttributes.UNDERLINE)
  } finally {
    setup.renderer.destroy()
  }
})

test("inline emphasis inside a quote inherits the quote color", async () => {
  const theme = ready()
  const quoteColor = concrete(theme.markdownQuote, "markdownQuote")
  const setup = await testRender(
    () => <MarkdownText content={"> quote **bold** text"} streaming={false} />,
    { width: 60, height: 6 },
  )
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("quote bold text")
    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const bold = spans.find((span) => span.text.includes("bold"))
    if (!bold) throw new Error("missing quote bold span")
    expect(bold.fg.equals(RGBA.fromHex(quoteColor))).toBe(true)
    expect(bold.attributes & TextAttributes.BOLD).toBe(TextAttributes.BOLD)
  } finally {
    setup.renderer.destroy()
  }
})

test("ATX heading closing hashes are stripped from the rendered title", async () => {
  ready()
  const setup = await testRender(() => <MarkdownText content={"# Title ###"} streaming={false} />, {
    width: 60,
    height: 6,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Title")
    expect(frame).not.toContain("###")
  } finally {
    setup.renderer.destroy()
  }
})

test("table cells keep inline styling and identifier underscores", async () => {
  const theme = ready()
  const content = [
    "| Kind | Example |",
    "|---|---|",
    "| code | `work/` |",
    "| bold | **bold** |",
    "| link | [label](https://e.test/docs) |",
    "| ident | foo_bar_baz |",
  ].join("\n")
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText content={content} streaming={false} />
      </box>
    ),
    { width: 100, height: 24 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("work/")
    expect(frame).toContain("bold")
    expect(frame).toContain("label")
    expect(frame).toContain("foo_bar_baz")
    expect(frame).not.toContain("**bold**")
    expect(frame).not.toContain("[label]")
    expect(frame).not.toContain("https://e.test")

    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const code = spans.find((span) => span.text === "work/")
    const bold = spans.find((span) => span.text === "bold")
    const link = spans.find((span) => span.text === "label")
    const ident = spans.find((span) => span.text.includes("foo_bar_baz"))
    if (!code || !bold || !link || !ident) throw new Error("missing table cell spans")
    expect(code.fg.equals(RGBA.fromHex(concrete(theme.markdownCode, "markdownCode")))).toBe(true)
    expect(bold.attributes & TextAttributes.BOLD).toBe(TextAttributes.BOLD)
    expect(link.fg.equals(RGBA.fromHex(concrete(theme.markdownLink, "markdownLink")))).toBe(true)
    expect(link.attributes & TextAttributes.UNDERLINE).toBe(TextAttributes.UNDERLINE)
    expect(ident.text).toContain("foo_bar_baz")
  } finally {
    setup.renderer.destroy()
  }
})

test("wide CJK and emoji table cells stay inside the available width", async () => {
  const theme = ready()
  const content = [
    "| 名称 | 说明 |",
    "|---|---|",
    "| 表格😀 | 👨‍👩‍👧‍👦 这是很长的描述 with emoji 🚀🚀🚀 |",
  ].join("\n")
  const width = 32
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText content={content} streaming={false} />
      </box>
    ),
    { width, height: 20 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("表格😀")
    expect(frame).toContain("说明")
    for (const line of frame.split("\n")) {
      expect(Bun.stringWidth(line)).toBeLessThanOrEqual(width)
    }
  } finally {
    setup.renderer.destroy()
  }
})

test("mermaid fallback captions required columns without duplicate titles", async () => {
  const theme = ready()
  const content =
    "```mermaid\nflowchart LR\n  A[request pipeline] --> B[permission validation] --> C[response rendering] --> D[completion notification]\n```"
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText content={content} streaming={false} />
      </box>
    ),
    { width: 36, height: 24 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/needs \d+ columns/)
    expect(frame.match(/mermaid/g)?.length ?? 0).toBe(1)
    for (const line of frame.split("\n")) {
      expect(Bun.stringWidth(line)).toBeLessThanOrEqual(36)
    }
  } finally {
    setup.renderer.destroy()
  }
})

test("mermaid art maps semantic roles to theme tokens", async () => {
  const theme = ready()
  const content = "```mermaid\nflowchart LR\n  A[Start] --> B[Done]\n```"
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText content={content} streaming={false} />
      </box>
    ),
    { width: 80, height: 20 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Start")
    expect(frame).toContain("Done")
    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const label = spans.find((span) => span.text.includes("Start"))
    const border = spans.find((span) => /[┌┐└┘]/.test(span.text))
    if (!label || !border) throw new Error("missing styled mermaid spans")
    expect(label.fg.equals(RGBA.fromHex(concrete(theme.text, "text")))).toBe(true)
    expect(border.fg.equals(RGBA.fromHex(concrete(theme.border, "border")))).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("list continuations render as body text instead of code", async () => {
  const theme = ready()
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText content={"- item\n    continuation"} streaming={false} />
      </box>
    ),
    { width: 60, height: 8 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("item")
    expect(frame).toContain("continuation")
    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const continuation = spans.find((span) => span.text.includes("continuation"))
    if (!continuation) throw new Error("missing continuation span")
    expect(continuation.bg.equals(RGBA.fromHex(concrete(theme.background, "background")))).toBe(
      true,
    )
    expect(continuation.bg.equals(RGBA.fromHex(concrete(theme.panel, "panel")))).toBe(false)
  } finally {
    setup.renderer.destroy()
  }
})

test("indented code preserves remaining indentation", async () => {
  const theme = ready()
  const setup = await testRender(
    () => (
      <box backgroundColor={theme.background} width="100%" height="100%">
        <MarkdownText content={"        nested code\n\t\tsecond tab"} streaming={false} />
      </box>
    ),
    { width: 60, height: 8 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    const nested = frame.split("\n").find((line) => line.includes("nested code"))
    expect(nested).toBeDefined()
    expect(nested?.startsWith("    nested code")).toBe(true)
    expect(frame).toContain("second tab")
  } finally {
    setup.renderer.destroy()
  }
})

test("heading depth changes the rendered style for ATX and setext headings", async () => {
  ready()
  for (const content of ["# Top\n\n### Deep", "Top\n===\n\nDeep\n---"]) {
    const setup = await testRender(() => <MarkdownText content={content} streaming={false} />, {
      width: 60,
      height: 10,
    })
    try {
      await setup.renderOnce()
      const frame = setup.captureCharFrame()
      expect(frame).toContain("Top")
      expect(frame).toContain("Deep")
      const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
      const top = spans.find((span) => span.text.includes("Top"))
      const deep = spans.find((span) => span.text.includes("Deep"))
      if (!top || !deep) throw new Error("missing heading spans")
      expect(top.attributes).not.toBe(deep.attributes)
    } finally {
      setup.renderer.destroy()
    }
  }
})

test("unmatched delimiters stay literal and partial fences stream without loss", async () => {
  ready()
  const literal = await testRender(
    () => <MarkdownText content={"Unmatched ** and * and ` tokens"} streaming={false} />,
    { width: 60, height: 8 },
  )
  try {
    await literal.renderOnce()
    const frame = literal.captureCharFrame()
    expect(frame).toContain("Unmatched ** and * and ` tokens")
  } finally {
    literal.renderer.destroy()
  }

  const [source, setSource] = createSignal("```ts\nconst partial =")
  const streaming = await testRender(() => <MarkdownText content={source()} streaming={true} />, {
    width: 60,
    height: 10,
  })
  try {
    await streaming.renderOnce()
    expect(streaming.captureCharFrame()).toContain("const partial =")
    setSource("```ts\nconst partial = 1\n```")
    await streaming.renderOnce()
    const frame = streaming.captureCharFrame()
    expect(frame).toContain("const partial = 1")
    expect(frame).toContain("ts")
  } finally {
    streaming.renderer.destroy()
  }
})
