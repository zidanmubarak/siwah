import { expect, test } from "bun:test"
import { RGBA, TextAttributes } from "@opentui/core"
import { testRender } from "@opentui/solid"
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
