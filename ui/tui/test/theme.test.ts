import { expect, test } from "bun:test"
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import {
  availableThemes,
  baseTheme,
  customThemes,
  degradeColor,
  degradeTheme,
  resolveTheme,
} from "../src/theme"

test("256-color and 16-color degradation returns palette colors", () => {
  expect(degradeColor("#ff0000", "256")).toBe("#ff0000")
  const ansi = degradeColor("#123456", "16")
  expect(ansi.startsWith("#")).toBe(true)
  expect(ansi.length).toBe(7)
  expect(degradeColor("transparent", "256")).toBe("transparent")
})

test("degraded themes keep the theme identity and semantic diff backgrounds", () => {
  const theme = resolveTheme("siwah-dark", false)
  const degraded = degradeTheme(theme, "256")
  expect(degraded.name).toBe("siwah-dark")
  expect(degraded.text.startsWith("#")).toBe(true)
  expect(degraded.background.startsWith("#")).toBe(true)
  expect(degraded.diffAddedBg).toBe("#005f5f")
  expect(degraded.diffRemovedBg).toBe("#5f0000")
  expect(degradeTheme(theme, "16").diffAddedBg).not.toBe(degradeTheme(theme, "16").diffRemovedBg)
  expect(degradeTheme(resolveTheme("mono", false), "256").diffAddedBg).toBe(
    resolveTheme("mono", false).diffAddedBg,
  )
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
  expect(baseTheme("terminal-native").background).toBe("transparent")
})
