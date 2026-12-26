import { expect, test } from "bun:test"
import { RGBA, TextAttributes } from "@opentui/core"
import { testRender } from "@opentui/solid"
import { TuiStore, type UiMessage } from "../src/state"
import {
  type BuiltinThemeName,
  baseTheme,
  overlayBackground,
  overlayBorderColor,
  resolveTheme,
  type ThemeColor,
} from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { MessageView } from "../src/ui/MessageView"
import { PromptBox } from "../src/ui/PromptBox"

const builtins: BuiltinThemeName[] = [
  "siwah-dark",
  "siwah-light",
  "obsidian-dark",
  "ivory-light",
  "classic-navy",
  "terminal-native",
  "tokyo-night",
  "solarized",
  "mono",
]

const contrastTokens = [
  "text",
  "muted",
  "dim",
  "accent",
  "accentAlt",
  "success",
  "warning",
  "error",
  "syntaxKeyword",
  "syntaxString",
  "syntaxNumber",
  "syntaxFunction",
  "syntaxType",
  "syntaxComment",
  "syntaxPunctuation",
  "markdownHeading",
  "markdownCode",
  "markdownLink",
  "markdownQuote",
] as const

function luminance(hex: string): number {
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

function ratio(a: string, b: string): number {
  const first = luminance(a)
  const second = luminance(b)
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05)
}

function concrete(color: ThemeColor, label: string): string {
  if (typeof color !== "string") throw new Error(`expected concrete ${label}`)
  return color
}

function readyStore() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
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
    const store = readyStore()
    const theme = store.theme()
    expect(theme.name).toBe("obsidian-dark")
    expect(theme.text).toBeDefined()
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
      const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
      const marker = spans.find((span) => span.text.includes("›"))
      const content = spans.find((span) => span.text.includes("Refactor"))
      const text = concrete(theme.text, "text")
      const accent = concrete(theme.accent, "accent")
      const surface = concrete(theme.panelAlt, "panelAlt")
      expect(marker?.fg.equals(RGBA.fromHex(accent))).toBe(true)
      expect(content?.fg.equals(RGBA.fromHex(text))).toBe(true)
      expect(content?.bg.equals(RGBA.fromHex(surface))).toBe(true)
      expect(ratio(text, surface)).toBeGreaterThanOrEqual(4.5)
      expect(ratio(accent, surface)).toBeGreaterThanOrEqual(4.5)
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

test("built-in concrete palettes satisfy computed WCAG AA contrasts", () => {
  for (const name of builtins) {
    const theme = baseTheme(name)
    if (theme.panel === undefined || theme.text === undefined) continue
    const panel = concrete(theme.panel, "panel")
    for (const key of contrastTokens) {
      expect(ratio(concrete(theme[key], key), panel)).toBeGreaterThanOrEqual(4.5)
    }
    expect(ratio(concrete(theme.text, "text"), panel)).toBeGreaterThanOrEqual(4.5)
    expect(
      ratio(concrete(theme.success, "success"), concrete(theme.diffAddedBg, "diffAddedBg")),
    ).toBeGreaterThanOrEqual(4.5)
    expect(
      ratio(concrete(theme.error, "error"), concrete(theme.diffRemovedBg, "diffRemovedBg")),
    ).toBeGreaterThanOrEqual(4.5)
    expect(
      ratio(concrete(theme.onAccent, "onAccent"), concrete(theme.accent, "accent")),
    ).toBeGreaterThanOrEqual(4.5)
    expect(
      ratio(concrete(theme.onWarning, "onWarning"), concrete(theme.warning, "warning")),
    ).toBeGreaterThanOrEqual(4.5)
  }
})

test("mono badges omit fixed colors and use reverse attributes instead of assuming a dark terminal", async () => {
  const store = new TuiStore()
  const theme = resolveTheme("mono", false)
  store.theme(theme)
  store.permissionMode("yolo")
  setActiveStore(store)
  setActiveTheme(theme)
  expect(theme.onWarning).toBeUndefined()
  expect(theme.warning).toBeUndefined()
  expect(theme.onAccent).toBeUndefined()
  expect(theme.accentAlt).toBeUndefined()
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx 1%"
        onChange={() => {}}
        onSubmit={() => false}
        onReady={() => {}}
      />
    ),
    { width: 80, height: 10 },
  )
  try {
    await setup.renderOnce()
    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const badge = spans.find((span) => span.text.includes("AUTO"))
    expect(badge).toBeDefined()
    expect((badge?.attributes ?? 0) & TextAttributes.INVERSE).toBe(TextAttributes.INVERSE)
  } finally {
    setup.renderer.destroy()
  }
})

test("terminal-default overlays keep terminal surfaces and both-polarity border contrast", () => {
  for (const name of ["mono", "terminal-native"] as const) {
    const theme = baseTheme(name)
    expect(overlayBackground(theme, "background")).toBeUndefined()
    expect(overlayBackground(theme, "panel")).toBeUndefined()
    expect(overlayBackground(theme, "panelAlt")).toBeUndefined()
    const border = overlayBorderColor(theme)
    expect(ratio(border, "#000000")).toBeGreaterThanOrEqual(3)
    expect(ratio(border, "#ffffff")).toBeGreaterThanOrEqual(3)
  }
  for (const name of builtins) {
    const theme = baseTheme(name)
    if (theme.panel === undefined) continue
    const panel = concrete(theme.panel, "panel")
    expect(overlayBackground(theme, "background")).toBe(concrete(theme.background, "background"))
    expect(overlayBackground(theme, "panel")).toBe(panel)
    expect(ratio(overlayBorderColor(theme), panel)).toBeGreaterThanOrEqual(3)
  }
})

test("mono and terminal-native omit default colors and keep glyphs readable", async () => {
  for (const name of ["mono", "terminal-native"] as const) {
    const store = new TuiStore()
    const theme = resolveTheme(name, false)
    expect(theme.text).toBeUndefined()
    expect(theme.background).toBeUndefined()
    expect(theme.panel).toBeUndefined()
    store.theme(theme)
    setActiveStore(store)
    setActiveTheme(theme)
    const setup = await testRender(() => <MessageView message={message()} document />, {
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
  }
})
