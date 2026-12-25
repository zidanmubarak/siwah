import { expect, test } from "bun:test"
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import {
  availableThemes,
  type BuiltinThemeName,
  baseTheme,
  customThemes,
  degradeColor,
  degradeTheme,
  resolveTheme,
} from "../src/theme"
import { prismColor } from "../src/ui/prism"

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

const foregroundKeys = [
  "text",
  "muted",
  "dim",
  "accent",
  "accentAlt",
  "success",
  "warning",
  "error",
  "user",
  "assistant",
  "tool",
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
  "markdownMarker",
  "diffHunkText",
  "diffMetaText",
] as const

const surfaceKeys = [
  "panel",
  "panelAlt",
  "selection",
  "diffAddedBg",
  "diffRemovedBg",
  "diffHunkBg",
] as const

function rgb(hex: string): [number, number, number] {
  const value = hex.replace("#", "")
  const full =
    value.length === 3
      ? value
          .split("")
          .map((part) => `${part}${part}`)
          .join("")
      : value
  return [
    Number.parseInt(full.slice(0, 2), 16),
    Number.parseInt(full.slice(2, 4), 16),
    Number.parseInt(full.slice(4, 6), 16),
  ]
}

function luminance(hex: string): number {
  const channels = rgb(hex).map((channel) => {
    const value = channel / 255
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * (channels[0] ?? 0) + 0.7152 * (channels[1] ?? 0) + 0.0722 * (channels[2] ?? 0)
}

function ratio(a: string, b: string): number {
  const first = luminance(a)
  const second = luminance(b)
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05)
}

function expectContrast(foreground: string | undefined, background: string | undefined): void {
  if (typeof foreground !== "string" || typeof background !== "string") {
    throw new Error(`expected concrete colors, received ${foreground} on ${background}`)
  }
  expect(ratio(foreground, background)).toBeGreaterThanOrEqual(4.5)
}

test("concrete built-in tokens meet AA contrast on their surfaces", () => {
  for (const name of builtins) {
    const theme = baseTheme(name)
    if (theme.panel === undefined || theme.text === undefined) continue
    for (const key of foregroundKeys) {
      expectContrast(theme[key], theme.panel)
    }
  }
})

test("concrete diff, selection, and badge tokens remain readable", () => {
  for (const name of builtins) {
    const theme = baseTheme(name)
    if (theme.panel === undefined || theme.text === undefined) continue
    for (const surface of surfaceKeys) {
      const background = theme[surface]
      if (background === undefined) continue
      for (const key of foregroundKeys) {
        expectContrast(theme[key], background)
      }
    }
    expectContrast(theme.onAccent, theme.accent)
    expectContrast(theme.onWarning, theme.warning)
  }
})

test("256-color and 16-color degradation returns palette colors and parses 3-digit hex", () => {
  expect(degradeColor("#ff0000", "256")).toBe("#ff0000")
  const short = degradeColor("#abc", "256")
  expect(short).toBe(degradeColor("#aabbcc", "256"))
  expect(short.startsWith("#")).toBe(true)
  expect(short.length).toBe(7)
  const ansi = degradeColor("#123456", "16")
  expect(ansi.startsWith("#")).toBe(true)
  expect(ansi.length).toBe(7)
  expect(degradeColor("transparent", "256")).toBe("transparent")
})

test("degraded themes keep the theme identity and semantic diff backgrounds", () => {
  const base = baseTheme("siwah-dark")
  const degraded = degradeTheme(base, "256")
  expect(degraded.name).toBe("siwah-dark")
  expect(degraded.dark).toBe(true)
  expect(degraded.text?.startsWith("#")).toBe(true)
  expect(degraded.background?.startsWith("#")).toBe(true)
  expect(degraded.diffAddedBg).not.toBe(degraded.diffRemovedBg)
  expect(degraded.diffAddedBg).not.toBe(degraded.panel)
  expect(degraded.diffRemovedBg).not.toBe(degraded.panel)
  expect(degraded.selection).not.toBe(degraded.panel)
  const mono = baseTheme("mono")
  expect(degradeTheme(mono, "256").diffAddedBg).toBe(mono.diffAddedBg)
})

test("degraded palettes preserve semantic distinctions at 256 and 16 colors", () => {
  for (const name of builtins) {
    const base = baseTheme(name)
    if (base.panel === undefined) continue
    for (const depth of ["256", "16"] as const) {
      const theme = degradeTheme(base, depth)
      expect(theme.diffAddedBg).not.toBe(theme.diffRemovedBg)
      expect(theme.diffAddedBg).not.toBe(theme.panel)
      expect(theme.diffRemovedBg).not.toBe(theme.panel)
      expect(theme.diffAddedBg).not.toBe(theme.panelAlt)
      expect(theme.diffRemovedBg).not.toBe(theme.panelAlt)
      expect(theme.selection).not.toBe(theme.panel)
      expect(theme.selection).not.toBe(theme.panelAlt)
    }
  }
})

test("degraded palettes keep readable contrast across surfaces", () => {
  for (const name of builtins) {
    const base = baseTheme(name)
    if (base.panel === undefined) continue
    for (const depth of ["256", "16"] as const) {
      const theme = degradeTheme(base, depth)
      for (const surface of surfaceKeys) {
        const background = theme[surface]
        if (background === undefined) continue
        for (const key of foregroundKeys) {
          expectContrast(theme[key], background)
        }
      }
      expectContrast(theme.onAccent, theme.accent)
      expectContrast(theme.onWarning, theme.warning)
    }
  }
})

test("256-color siwah-light degradation keeps neutral and tinted surfaces in their hue family", () => {
  const degraded = degradeTheme(baseTheme("siwah-light"), "256")
  const spread = (value: string | undefined): number => {
    if (typeof value !== "string") throw new Error("expected concrete degraded color")
    const [red, green, blue] = rgb(value)
    return Math.max(red, green, blue) - Math.min(red, green, blue)
  }
  expect(spread(degraded.background)).toBeLessThanOrEqual(10)
  expect(degraded.background).not.toBe("#d7ffff")
  const selection = degraded.selection
  if (typeof selection !== "string") throw new Error("expected concrete selection color")
  const [selectionRed, selectionGreen, selectionBlue] = rgb(selection)
  expect(selectionBlue).toBeGreaterThan(selectionRed)
  expect(selectionBlue).toBeGreaterThan(selectionGreen)
  expect(selection).not.toBe("#ffd7ff")
  const removed = degraded.diffRemovedBg
  if (typeof removed !== "string") throw new Error("expected concrete removed color")
  const [removedRed, removedGreen, removedBlue] = rgb(removed)
  expect(removedRed).toBeGreaterThan(removedGreen)
  expect(removedRed).toBeGreaterThan(removedBlue)
  expect(removed).not.toBe("#e4e4e4")
  const added = degraded.diffAddedBg
  if (typeof added !== "string") throw new Error("expected concrete added color")
  const [addedRed, addedGreen, addedBlue] = rgb(added)
  expect(addedGreen).toBeGreaterThan(addedRed)
  expect(addedGreen).toBeGreaterThan(addedBlue)
})

test("mono and terminal-native use terminal defaults rather than white-on-transparent", () => {
  const mono = resolveTheme("mono", false)
  expect(mono.text).toBeUndefined()
  expect(mono.background).toBeUndefined()
  expect(mono.panel).toBeUndefined()
  expect(mono.panelAlt).toBeUndefined()
  expect(mono.dark).toBe(true)
  expect(mono.onAccent).toBe("#ffffff")
  expect(mono.onWarning).toBe("#ffffff")
  expect(luminance(mono.onAccent as string)).toBeGreaterThan(0.9)
  expect(ratio(mono.onWarning as string, "#000000")).toBeGreaterThanOrEqual(4.5)
  const native = baseTheme("terminal-native")
  expect(native.text).toBeUndefined()
  expect(native.background).toBeUndefined()
  expect(native.panel).toBeUndefined()
  expect(native.panelAlt).toBeUndefined()
  expect(native.onAccent).toBeDefined()
  expect(native.onWarning).toBeDefined()
  for (const depth of ["256", "16"] as const) {
    const degradedMono = degradeTheme(mono, depth)
    expect(degradedMono.text).toBeUndefined()
    expect(degradedMono.background).toBeUndefined()
    expect(degradedMono.panel).toBeUndefined()
    expect(degradedMono.panelAlt).toBeUndefined()
    expect(degradedMono.diffAddedBg).toBeUndefined()
    expect(degradedMono.selection).toBeUndefined()
    expect(degradedMono.onAccent).toBe("#ffffff")
    expect(degradedMono.onWarning).toBe("#ffffff")
    const degradedNative = degradeTheme(native, depth)
    expect(degradedNative.text).toBeUndefined()
    expect(degradedNative.background).toBeUndefined()
    expect(degradedNative.panel).toBeUndefined()
    expect(degradedNative.panelAlt).toBeUndefined()
  }
})

function themeFixture(root: string, relative: string, name: string, accent: string): void {
  const path = join(root, relative)
  mkdirSync(path, { recursive: true })
  writeFileSync(
    join(path, `${name}.json`),
    JSON.stringify({ name, dark: true, colors: { accent, text: "#eeeeee" } }),
  )
}

test("custom themes load from user and project directories with project precedence", () => {
  const root = mkdtempSync(join(tmpdir(), "siwah-theme-"))
  const home = join(root, "home")
  const workspace = join(root, "workspace")
  mkdirSync(home, { recursive: true })
  mkdirSync(workspace, { recursive: true })
  themeFixture(home, "harness/themes", "ocean", "#111111")
  themeFixture(workspace, ".siwah/themes", "ocean", "#222222")
  themeFixture(workspace, ".siwah/themes", "forest", "#00ff00")

  const loaded = customThemes(home, workspace)
  expect(loaded.get("ocean")?.accent).toBe("#222222")
  expect(loaded.get("forest")?.accent).toBe("#00ff00")
  expect(availableThemes(home, workspace)).toContain("forest")

  const oldHome = process.env.SIWAH_HOME
  const oldWorkspace = process.env.SIWAH_WORKSPACE
  process.env.SIWAH_HOME = home
  process.env.SIWAH_WORKSPACE = workspace
  try {
    expect(resolveTheme("forest", false).name).toBe("forest")
  } finally {
    if (oldHome === undefined) delete process.env.SIWAH_HOME
    else process.env.SIWAH_HOME = oldHome
    if (oldWorkspace === undefined) delete process.env.SIWAH_WORKSPACE
    else process.env.SIWAH_WORKSPACE = oldWorkspace
  }
})

test("custom themes can override new tokens and keep their own degradation", () => {
  const root = mkdtempSync(join(tmpdir(), "siwah-theme-override-"))
  const home = join(root, "home")
  const workspace = join(root, "workspace")
  const directory = join(home, "harness/themes")
  mkdirSync(directory, { recursive: true })
  mkdirSync(workspace, { recursive: true })
  writeFileSync(
    join(directory, "obsidian-dark.json"),
    JSON.stringify({
      name: "obsidian-dark",
      dark: true,
      colors: {
        syntaxKeyword: "#123456",
        markdownLink: "#123",
        diffAddedBg: "#102030",
        diffRemovedBg: "#302010",
      },
    }),
  )

  const custom = customThemes(home, workspace).get("obsidian-dark")
  expect(custom).toBeDefined()
  if (!custom) throw new Error("custom theme was not loaded")
  expect(custom.syntaxKeyword).toBe("#123456")
  expect(custom.markdownLink).toBe("#123")
  expect(custom.diffAddedBg).toBe("#102030")
  expect(custom.diffRemovedBg).toBe("#302010")
  expect(custom.text).toBe(baseTheme("siwah-dark").text)
  expect(custom.syntaxFunction).toBe(baseTheme("siwah-dark").syntaxFunction)
  expect(prismColor(custom, "keyword")).toBe("#123456")
  expect(prismColor(custom, "string")).toBe(baseTheme("siwah-dark").syntaxString)

  const oldHome = process.env.SIWAH_HOME
  const oldWorkspace = process.env.SIWAH_WORKSPACE
  const oldColorterm = process.env.COLORTERM
  const oldTerm = process.env.TERM
  process.env.SIWAH_HOME = home
  process.env.SIWAH_WORKSPACE = workspace
  process.env.COLORTERM = "truecolor"
  process.env.TERM = "xterm-256color"
  try {
    const resolved = resolveTheme("obsidian-dark", false, workspace)
    expect(resolved.syntaxKeyword).toBe("#123456")
    expect(prismColor(resolved, "keyword")).toBe("#123456")
    const degraded = degradeTheme(custom, "256")
    expect(degraded.syntaxKeyword).toBe(degradeTheme(resolved, "256").syntaxKeyword)
    expect(prismColor(degraded, "keyword")).toBe(degraded.syntaxKeyword)
    expect(degraded.diffAddedBg).not.toBe("#005f5f")
    expect(degraded.diffRemovedBg).not.toBe("#5f0000")
    expect(degraded.diffAddedBg).not.toBe(degraded.diffRemovedBg)
  } finally {
    if (oldHome === undefined) delete process.env.SIWAH_HOME
    else process.env.SIWAH_HOME = oldHome
    if (oldWorkspace === undefined) delete process.env.SIWAH_WORKSPACE
    else process.env.SIWAH_WORKSPACE = oldWorkspace
    if (oldColorterm === undefined) delete process.env.COLORTERM
    else process.env.COLORTERM = oldColorterm
    if (oldTerm === undefined) delete process.env.TERM
    else process.env.TERM = oldTerm
  }
})

test("custom themes accept 3- and 6-digit hex colors", () => {
  const root = mkdtempSync(join(tmpdir(), "siwah-theme-short-"))
  const home = join(root, "home")
  const workspace = join(root, "workspace")
  const directory = join(home, "harness/themes")
  mkdirSync(directory, { recursive: true })
  mkdirSync(workspace, { recursive: true })
  writeFileSync(
    join(directory, "short.json"),
    JSON.stringify({
      name: "short",
      dark: false,
      colors: { accent: "#abc", syntaxKeyword: "#123456" },
    }),
  )
  const loaded = customThemes(home, workspace).get("short")
  expect(loaded?.accent).toBe("#abc")
  expect(loaded?.syntaxKeyword).toBe("#123456")
  expect(loaded?.dark).toBe(false)
  expect(loaded?.panel).toBe(baseTheme("siwah-light").panel)
})

test("modern truecolor terminals keep base colors while 256-color stays deterministic", () => {
  const oldNoColor = process.env.NO_COLOR
  const oldColorterm = process.env.COLORTERM
  const oldTerm = process.env.TERM
  const oldTermProgram = process.env.TERM_PROGRAM
  const oldWtSession = process.env.WT_SESSION
  try {
    delete process.env.NO_COLOR
    delete process.env.COLORTERM
    delete process.env.TERM_PROGRAM
    delete process.env.WT_SESSION
    process.env.TERM = "xterm-256color"
    const degraded = resolveTheme("siwah-dark", false)
    expect(degraded.background).not.toBe("#15151b")

    process.env.COLORTERM = "truecolor"
    expect(resolveTheme("siwah-dark", false).background).toBe("#15151b")

    delete process.env.COLORTERM
    process.env.TERM = "xterm-kitty"
    expect(resolveTheme("siwah-dark", false).background).toBe("#15151b")

    process.env.TERM = "xterm-256color"
    process.env.TERM_PROGRAM = "WezTerm"
    expect(resolveTheme("siwah-dark", false).background).toBe("#15151b")
  } finally {
    if (oldNoColor === undefined) delete process.env.NO_COLOR
    else process.env.NO_COLOR = oldNoColor
    if (oldColorterm === undefined) delete process.env.COLORTERM
    else process.env.COLORTERM = oldColorterm
    if (oldTerm === undefined) delete process.env.TERM
    else process.env.TERM = oldTerm
    if (oldTermProgram === undefined) delete process.env.TERM_PROGRAM
    else process.env.TERM_PROGRAM = oldTermProgram
    if (oldWtSession === undefined) delete process.env.WT_SESSION
    else process.env.WT_SESSION = oldWtSession
  }
})

test("invalid custom theme files are ignored", () => {
  const root = mkdtempSync(join(tmpdir(), "siwah-theme-bad-"))
  const directory = join(root, "harness/themes")
  mkdirSync(directory, { recursive: true })
  writeFileSync(join(directory, "bad.json"), "{not json")
  writeFileSync(join(directory, "empty.json"), JSON.stringify({ name: "empty", colors: {} }))
  expect(customThemes(root, join(root, "workspace")).size).toBe(0)
})

test("obsidian dark and the redesign palettes are built in", () => {
  expect(baseTheme("obsidian-dark").background).toBe("#141414")
  expect(baseTheme("obsidian-dark").accent).toBe("#DABB79")
  expect(baseTheme("ivory-light").dark).toBe(false)
  expect(baseTheme("classic-navy").background).toBe("#111722")
  expect(baseTheme("terminal-native").background).toBeUndefined()
})
