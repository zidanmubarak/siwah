/**
 * TUI themes. Colors are only one channel of information: every status also has
 * a text label and a symbol. NO_COLOR selects the mono theme.
 */

import { existsSync, readdirSync, readFileSync } from "node:fs"
import { homedir } from "node:os"
import { basename, join } from "node:path"
import { RGBA } from "@opentui/core"

export type BuiltinThemeName =
  | "siwah-dark"
  | "siwah-light"
  | "obsidian-dark"
  | "ivory-light"
  | "classic-navy"
  | "terminal-native"
  | "tokyo-night"
  | "solarized"
  | "mono"
export type ThemeName = string
export type ThemeColor = string | undefined

export type Theme = {
  name: string
  dark: boolean
  background: ThemeColor
  panel: ThemeColor
  panelAlt: ThemeColor
  border: ThemeColor
  borderFocus: ThemeColor
  text: ThemeColor
  muted: ThemeColor
  dim: ThemeColor
  accent: ThemeColor
  accentAlt: ThemeColor
  success: ThemeColor
  warning: ThemeColor
  error: ThemeColor
  user: ThemeColor
  assistant: ThemeColor
  tool: ThemeColor
  diffAddedBg: ThemeColor
  diffRemovedBg: ThemeColor
  selection: ThemeColor
  syntaxKeyword: ThemeColor
  syntaxString: ThemeColor
  syntaxNumber: ThemeColor
  syntaxFunction: ThemeColor
  syntaxType: ThemeColor
  syntaxComment: ThemeColor
  syntaxPunctuation: ThemeColor
  markdownHeading: ThemeColor
  markdownCode: ThemeColor
  markdownLink: ThemeColor
  markdownQuote: ThemeColor
  markdownMarker: ThemeColor
  diffHunkBg: ThemeColor
  diffHunkText: ThemeColor
  diffMetaText: ThemeColor
  onAccent: ThemeColor
  onWarning: ThemeColor
}

/** Themes that intentionally paint no foreground or background of their own. */
export function isTerminalDefaultTheme(theme: Theme): boolean {
  const transparent = (color: ThemeColor) => color === undefined || color === "transparent"
  return transparent(theme.text) && transparent(theme.background)
}

/**
 * Overlays use the panel surface when the theme defines one. Terminal-default
 * themes keep the terminal background instead of guessing black/white because
 * their default foreground may contrast with either terminal polarity.
 */
export function overlayBackground(
  theme: Theme,
  layer: "background" | "panel" | "panelAlt" = "panel",
): ThemeColor {
  const color = theme[layer]
  if (color !== undefined && color !== "transparent") return color
  if (isTerminalDefaultTheme(theme)) return undefined
  return theme.dark ? "#000000" : "#ffffff"
}

/**
 * Background for overlay boxes. Terminal-default themes still need an opaque
 * fill to erase underlying glyphs, so use the terminal's own default background
 * rather than guessing black or white.
 */
export function overlaySurface(
  theme: Theme,
  layer: "background" | "panel" | "panelAlt" = "panel",
): string | RGBA {
  const color = overlayBackground(theme, layer)
  return color ?? RGBA.defaultBackground()
}

/** High-contrast modal boundary that works on both terminal polarities. */
export function overlayBorderColor(theme: Theme): string {
  const candidates =
    overlayBackground(theme) === undefined
      ? [theme.border, theme.borderFocus]
      : [theme.borderFocus, theme.border]
  for (const color of candidates) {
    if (typeof color === "string" && color !== "transparent") return color
  }
  return "#888888"
}

/**
 * Scrim painted behind overlays. Only color-capable themes dim the background;
 * monochrome and terminal-default themes keep it unchanged.
 */
export function overlayScrim(theme: Theme, opacity = 0.72): RGBA | undefined {
  if (process.env.NO_COLOR !== undefined) return undefined
  if (theme.name === "mono" || isTerminalDefaultTheme(theme)) return undefined
  const color = theme.background
  if (typeof color !== "string" || color === "transparent") return undefined
  const scrim = RGBA.fromHex(color)
  scrim.a = opacity
  return scrim
}

/** Palette roles by intent so the next layout does not consume raw color keys. */
export type SemanticTokens = {
  background: ThemeColor
  surface: ThemeColor
  surfaceElevated: ThemeColor
  borderSubtle: ThemeColor
  borderActive: ThemeColor
  textPrimary: ThemeColor
  textSecondary: ThemeColor
  textTertiary: ThemeColor
  accent: ThemeColor
  accentAlt: ThemeColor
  success: ThemeColor
  warning: ThemeColor
  error: ThemeColor
  selection: ThemeColor
  onAccent: ThemeColor
  onWarning: ThemeColor
}

export function semanticTokens(theme: Theme): SemanticTokens {
  return {
    background: theme.background,
    surface: theme.panel,
    surfaceElevated: theme.panelAlt,
    borderSubtle: theme.border,
    borderActive: theme.borderFocus,
    textPrimary: theme.text,
    textSecondary: theme.muted,
    textTertiary: theme.dim,
    accent: theme.accent,
    accentAlt: theme.accentAlt,
    success: theme.success,
    warning: theme.warning,
    error: theme.error,
    selection: theme.selection,
    onAccent: theme.onAccent,
    onWarning: theme.onWarning,
  }
}

const themes: Record<BuiltinThemeName, Theme> = {
  "siwah-dark": {
    name: "siwah-dark",
    dark: true,
    background: "#15151b",
    panel: "#151B24",
    panelAlt: "#1C2532",
    border: "#2D3A4B",
    borderFocus: "#d4a63a",
    text: "#d7dae0",
    muted: "#9CAAC0",
    dim: "#91A0B7",
    accent: "#d4a63a",
    accentAlt: "#EF7592",
    success: "#8ED3A0",
    warning: "#F0B35E",
    error: "#F07C86",
    user: "#8CB9F6",
    assistant: "#d7dae0",
    tool: "#d4a63a",
    diffAddedBg: "#16291f",
    diffRemovedBg: "#2e1b23",
    selection: "#232F42",
    syntaxKeyword: "#C6A0DA",
    syntaxString: "#95D5A2",
    syntaxNumber: "#F5A97F",
    syntaxFunction: "#8AADF4",
    syntaxType: "#8BD5CA",
    syntaxComment: "#97A6BD",
    syntaxPunctuation: "#AAB6C8",
    markdownHeading: "#E2BC62",
    markdownCode: "#95D5A2",
    markdownLink: "#8CB9F6",
    markdownQuote: "#A0AEC4",
    markdownMarker: "#C9A752",
    diffHunkBg: "#1B2A3C",
    diffHunkText: "#B8C6DE",
    diffMetaText: "#9CAAC0",
    onAccent: "#15151b",
    onWarning: "#15151b",
  },
  "siwah-light": {
    name: "siwah-light",
    dark: false,
    background: "#F6F7FA",
    panel: "#FFFFFF",
    panelAlt: "#EEF1F6",
    border: "#D6DEE9",
    borderFocus: "#B45309",
    text: "#17202B",
    muted: "#4B5869",
    dim: "#596677",
    accent: "#A44705",
    accentAlt: "#0E766E",
    success: "#177245",
    warning: "#8A5A00",
    error: "#B42318",
    user: "#1D4ED8",
    assistant: "#17202B",
    tool: "#7A4E00",
    diffAddedBg: "#E3F2E8",
    diffRemovedBg: "#F9E7E8",
    selection: "#E4EDF9",
    syntaxKeyword: "#6E2C91",
    syntaxString: "#176B45",
    syntaxNumber: "#8A4B00",
    syntaxFunction: "#1D4ED8",
    syntaxType: "#0B6E75",
    syntaxComment: "#556273",
    syntaxPunctuation: "#526071",
    markdownHeading: "#8A3A00",
    markdownCode: "#176B45",
    markdownLink: "#1D4ED8",
    markdownQuote: "#4B5869",
    markdownMarker: "#7A4E00",
    diffHunkBg: "#EAF1FB",
    diffHunkText: "#334155",
    diffMetaText: "#4B5869",
    onAccent: "#FFFFFF",
    onWarning: "#FFFFFF",
  },
  "tokyo-night": {
    name: "tokyo-night",
    dark: true,
    background: "#1a1b26",
    panel: "#202330",
    panelAlt: "#292e42",
    border: "#414868",
    borderFocus: "#7aa2f7",
    text: "#c0caf5",
    muted: "#a9b1d6",
    dim: "#949EC9",
    accent: "#7aa2f7",
    accentAlt: "#bb9af7",
    success: "#9ece6a",
    warning: "#e0af68",
    error: "#f7768e",
    user: "#7dcfff",
    assistant: "#c0caf5",
    tool: "#e0af68",
    diffAddedBg: "#12351f",
    diffRemovedBg: "#3a1620",
    selection: "#283452",
    syntaxKeyword: "#bb9af7",
    syntaxString: "#9ece6a",
    syntaxNumber: "#ff9e64",
    syntaxFunction: "#7aa2f7",
    syntaxType: "#2ac3de",
    syntaxComment: "#949EC9",
    syntaxPunctuation: "#a9b1d6",
    markdownHeading: "#7aa2f7",
    markdownCode: "#9ece6a",
    markdownLink: "#7dcfff",
    markdownQuote: "#a9b1d6",
    markdownMarker: "#e0af68",
    diffHunkBg: "#2b3150",
    diffHunkText: "#c0caf5",
    diffMetaText: "#a9b1d6",
    onAccent: "#1a1b26",
    onWarning: "#1a1b26",
  },
  solarized: {
    name: "solarized",
    dark: true,
    background: "#002b36",
    panel: "#073642",
    panelAlt: "#083b48",
    border: "#586e75",
    borderFocus: "#268bd2",
    text: "#eee8d5",
    muted: "#C2D0CF",
    dim: "#9BB0B5",
    accent: "#70BBEF",
    accentAlt: "#A7A9F5",
    success: "#B5C93B",
    warning: "#E0B43F",
    error: "#FF8A85",
    user: "#4EC9C0",
    assistant: "#eee8d5",
    tool: "#E0B43F",
    diffAddedBg: "#0b3b2e",
    diffRemovedBg: "#4a1f20",
    selection: "#0d4350",
    syntaxKeyword: "#A7A9F5",
    syntaxString: "#B5C93B",
    syntaxNumber: "#FF9D6C",
    syntaxFunction: "#70BBEF",
    syntaxType: "#4EC9C0",
    syntaxComment: "#9BB0B5",
    syntaxPunctuation: "#C2D0CF",
    markdownHeading: "#E0B43F",
    markdownCode: "#4EC9C0",
    markdownLink: "#70BBEF",
    markdownQuote: "#C2D0CF",
    markdownMarker: "#B5C93B",
    diffHunkBg: "#0b3e4d",
    diffHunkText: "#eee8d5",
    diffMetaText: "#C2D0CF",
    onAccent: "#002b36",
    onWarning: "#002b36",
  },
  "obsidian-dark": {
    name: "obsidian-dark",
    dark: true,
    background: "#141414",
    panel: "#1D1D1D",
    panelAlt: "#252525",
    border: "#393939",
    borderFocus: "#DABB79",
    text: "#E5E5E5",
    muted: "#B3B3B3",
    dim: "#9C9C9C",
    accent: "#DABB79",
    accentAlt: "#BFA76E",
    success: "#8CB79B",
    warning: "#E5AB65",
    error: "#D98C88",
    user: "#A6A6A6",
    assistant: "#E5E5E5",
    tool: "#A6A6A6",
    diffAddedBg: "#1B2A23",
    diffRemovedBg: "#2D1F20",
    selection: "#2B2A25",
    syntaxKeyword: "#C6A0DA",
    syntaxString: "#9BCB9B",
    syntaxNumber: "#F5A97F",
    syntaxFunction: "#8AADF4",
    syntaxType: "#8BD5CA",
    syntaxComment: "#A6A6A6",
    syntaxPunctuation: "#B8B8B8",
    markdownHeading: "#DABB79",
    markdownCode: "#9BCB9B",
    markdownLink: "#8AADF4",
    markdownQuote: "#A8A8A8",
    markdownMarker: "#BFA76E",
    diffHunkBg: "#2A2A2A",
    diffHunkText: "#D0D0D0",
    diffMetaText: "#A8A8A8",
    onAccent: "#141414",
    onWarning: "#141414",
  },
  "ivory-light": {
    name: "ivory-light",
    dark: false,
    background: "#F7F5EF",
    panel: "#FFFFFF",
    panelAlt: "#EFEBE0",
    border: "#D7D0C0",
    borderFocus: "#9A762F",
    text: "#24211C",
    muted: "#5F584E",
    dim: "#6B6459",
    accent: "#7E5C1C",
    accentAlt: "#6B4C7A",
    success: "#2F6B4C",
    warning: "#8A5210",
    error: "#A34B47",
    user: "#5F584E",
    assistant: "#24211C",
    tool: "#6B6459",
    diffAddedBg: "#E3EFE7",
    diffRemovedBg: "#F4E0DE",
    selection: "#F0E8D8",
    syntaxKeyword: "#6A3C8E",
    syntaxString: "#2F6B4C",
    syntaxNumber: "#8A4B00",
    syntaxFunction: "#2C4F8A",
    syntaxType: "#266B73",
    syntaxComment: "#655E54",
    syntaxPunctuation: "#554E45",
    markdownHeading: "#7A5A1E",
    markdownCode: "#2F6B4C",
    markdownLink: "#2C4F8A",
    markdownQuote: "#655E54",
    markdownMarker: "#7E5C1C",
    diffHunkBg: "#EDE8DC",
    diffHunkText: "#4A4338",
    diffMetaText: "#655E54",
    onAccent: "#FFFFFF",
    onWarning: "#FFFFFF",
  },
  "classic-navy": {
    name: "classic-navy",
    dark: true,
    background: "#111722",
    panel: "#17202E",
    panelAlt: "#1D293A",
    border: "#334054",
    borderFocus: "#DABB79",
    text: "#DCE4EF",
    muted: "#93A2B7",
    dim: "#94A3BA",
    accent: "#DABB79",
    accentAlt: "#BBA36A",
    success: "#8CB79B",
    warning: "#E5AB65",
    error: "#D98C88",
    user: "#93A2B7",
    assistant: "#DCE4EF",
    tool: "#93A2B7",
    diffAddedBg: "#172D27",
    diffRemovedBg: "#2E1C22",
    selection: "#25344A",
    syntaxKeyword: "#C6A0DA",
    syntaxString: "#8FC7A3",
    syntaxNumber: "#F5A97F",
    syntaxFunction: "#8AADF4",
    syntaxType: "#8BD5CA",
    syntaxComment: "#94A3BA",
    syntaxPunctuation: "#A9B7CB",
    markdownHeading: "#DABB79",
    markdownCode: "#8FC7A3",
    markdownLink: "#8AADF4",
    markdownQuote: "#9DACC2",
    markdownMarker: "#C9B27E",
    diffHunkBg: "#1F2C40",
    diffHunkText: "#C7D2E3",
    diffMetaText: "#93A2B7",
    onAccent: "#17202E",
    onWarning: "#17202E",
  },
  "terminal-native": {
    name: "terminal-native",
    dark: true,
    background: undefined,
    panel: undefined,
    panelAlt: undefined,
    border: "#666666",
    borderFocus: "#ffffaf",
    text: undefined,
    muted: undefined,
    dim: undefined,
    accent: "#ffffaf",
    accentAlt: "#d7d7a0",
    success: "#87d787",
    warning: "#ffd787",
    error: "#ff8787",
    user: "#bbbbbb",
    assistant: undefined,
    tool: "#bbbbbb",
    diffAddedBg: undefined,
    diffRemovedBg: undefined,
    selection: undefined,
    syntaxKeyword: "#ffffaf",
    syntaxString: "#87d787",
    syntaxNumber: "#ffd787",
    syntaxFunction: "#87d7ff",
    syntaxType: "#87d7d7",
    syntaxComment: undefined,
    syntaxPunctuation: undefined,
    markdownHeading: "#ffffaf",
    markdownCode: "#87d7d7",
    markdownLink: "#87d7ff",
    markdownQuote: undefined,
    markdownMarker: "#d7d7a0",
    diffHunkBg: undefined,
    diffHunkText: undefined,
    diffMetaText: undefined,
    onAccent: "#000000",
    onWarning: "#000000",
  },
  mono: {
    name: "mono",
    dark: true,
    background: undefined,
    panel: undefined,
    panelAlt: undefined,
    border: "#888888",
    borderFocus: "#888888",
    text: undefined,
    muted: undefined,
    dim: undefined,
    accent: undefined,
    accentAlt: undefined,
    success: undefined,
    warning: undefined,
    error: undefined,
    user: undefined,
    assistant: undefined,
    tool: undefined,
    diffAddedBg: undefined,
    diffRemovedBg: undefined,
    selection: undefined,
    syntaxKeyword: undefined,
    syntaxString: undefined,
    syntaxNumber: undefined,
    syntaxFunction: undefined,
    syntaxType: undefined,
    syntaxComment: undefined,
    syntaxPunctuation: undefined,
    markdownHeading: undefined,
    markdownCode: undefined,
    markdownLink: undefined,
    markdownQuote: undefined,
    markdownMarker: undefined,
    diffHunkBg: undefined,
    diffHunkText: undefined,
    diffMetaText: undefined,
    onAccent: undefined,
    onWarning: undefined,
  },
}

const themeNames = Object.keys(themes) as BuiltinThemeName[]

const ansi16 = [
  "#000000",
  "#800000",
  "#008000",
  "#808000",
  "#000080",
  "#800080",
  "#008080",
  "#c0c0c0",
  "#808080",
  "#ff0000",
  "#00ff00",
  "#ffff00",
  "#0000ff",
  "#ff00ff",
  "#00ffff",
  "#ffffff",
]

function xterm256(): string[] {
  const palette = [...ansi16]
  const levels = [0, 95, 135, 175, 215, 255]
  for (const red of levels) {
    for (const green of levels) {
      for (const blue of levels) {
        palette.push(
          `#${[red, green, blue].map((value) => value.toString(16).padStart(2, "0")).join("")}`,
        )
      }
    }
  }
  for (let index = 0; index < 24; index += 1) {
    const value = 8 + index * 10
    const hex = value.toString(16).padStart(2, "0")
    palette.push(`#${hex}${hex}${hex}`)
  }
  return palette
}

type RGB = [number, number, number]
type PaletteDepth = "256" | "16"

function rgb(color: string): RGB | null {
  const match = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(color)
  if (!match) return null
  const raw = match[1] ?? ""
  const expanded =
    raw.length === 3
      ? raw
          .split("")
          .map((part) => `${part}${part}`)
          .join("")
      : raw
  const value = Number.parseInt(expanded, 16)
  return [(value >> 16) & 0xff, (value >> 8) & 0xff, value & 0xff]
}

function linearChannel(channel: number): number {
  const value = channel / 255
  return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
}

function luminanceOf(source: RGB): number {
  const red = linearChannel(source[0])
  const green = linearChannel(source[1])
  const blue = linearChannel(source[2])
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue
}

function relativeLuminance(color: string): number | null {
  const source = rgb(color)
  return source ? luminanceOf(source) : null
}

function contrastFromLuminance(first: number, second: number): number {
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05)
}

type PaletteEntry = { color: string; rgb: RGB; luminance: number }

function paletteEntries(colors: string[]): PaletteEntry[] {
  return colors.flatMap((color) => {
    const parsed = rgb(color)
    return parsed ? [{ color, rgb: parsed, luminance: luminanceOf(parsed) }] : []
  })
}

const palettes: Record<PaletteDepth, PaletteEntry[]> = {
  "256": paletteEntries(xterm256()),
  "16": paletteEntries(ansi16),
}

function rgbDistance(source: RGB, target: RGB): number {
  return (source[0] - target[0]) ** 2 + (source[1] - target[1]) ** 2 + (source[2] - target[2]) ** 2
}

function chromaOf(source: RGB): number {
  return Math.max(source[0], source[1], source[2]) - Math.min(source[0], source[1], source[2])
}

function hueOf(source: RGB): number | null {
  const red = source[0]
  const green = source[1]
  const blue = source[2]
  const maximum = Math.max(red, green, blue)
  const chroma = maximum - Math.min(red, green, blue)
  if (chroma === 0) return null
  let hue: number
  if (maximum === red) hue = ((green - blue) / chroma) % 6
  else if (maximum === green) hue = (blue - red) / chroma + 2
  else hue = (red - green) / chroma + 4
  return (hue * 60 + 360) % 360
}

function hueDistance(first: number, second: number): number {
  const delta = Math.abs(first - second) % 360
  return delta > 180 ? 360 - delta : delta
}

function surfaceScore(
  depth: PaletteDepth,
  source: RGB,
  sourceLuminance: number,
  entry: PaletteEntry,
): number {
  const distance = rgbDistance(source, entry.rgb)
  // The 16-color palette needs luminance matching to keep limited colors readable.
  if (depth === "16") {
    const delta = (sourceLuminance - entry.luminance) * 255 * 2
    return distance + delta * delta
  }
  return distance
}

function pickSurfaceColor(
  depth: PaletteDepth,
  source: RGB,
  sourceLuminance: number,
  excluded: ReadonlySet<string>,
  preserveHue: boolean,
): string {
  const sourceHue = hueOf(source)
  if (
    preserveHue &&
    depth === "256" &&
    Math.max(source[0], source[1], source[2]) >= 128 &&
    chromaOf(source) >= 10 &&
    sourceHue !== null
  ) {
    let hueFamily: string | undefined
    let hueFamilyDistance = Number.POSITIVE_INFINITY
    for (const entry of palettes[depth]) {
      if (excluded.has(entry.color)) continue
      if (Math.max(entry.rgb[0], entry.rgb[1], entry.rgb[2]) < 128) continue
      if (chromaOf(entry.rgb) < 12) continue
      const candidateHue = hueOf(entry.rgb)
      if (candidateHue === null || hueDistance(sourceHue, candidateHue) > 30) continue
      const distance = rgbDistance(source, entry.rgb)
      if (distance < hueFamilyDistance) {
        hueFamilyDistance = distance
        hueFamily = entry.color
      }
    }
    if (hueFamily !== undefined) return hueFamily
  }
  let bestAllowed: string | undefined
  let bestAllowedScore = Number.POSITIVE_INFINITY
  let bestFallback = palettes[depth][0]?.color ?? "#000000"
  let bestFallbackScore = Number.POSITIVE_INFINITY
  for (const entry of palettes[depth]) {
    const score = surfaceScore(depth, source, sourceLuminance, entry)
    if (score < bestFallbackScore) {
      bestFallbackScore = score
      bestFallback = entry.color
    }
    if (excluded.has(entry.color)) continue
    if (score < bestAllowedScore) {
      bestAllowedScore = score
      bestAllowed = entry.color
    }
  }
  return bestAllowed ?? bestFallback
}

function pickReadableColor(
  depth: PaletteDepth,
  source: RGB,
  surfaces: readonly number[],
  minimum: number,
): string {
  let best: string | undefined
  let bestDistance = Number.POSITIVE_INFINITY
  let fallback = palettes[depth][0]?.color ?? "#000000"
  let fallbackContrast = -1
  let fallbackDistance = Number.POSITIVE_INFINITY
  for (const entry of palettes[depth]) {
    let minContrast = Number.POSITIVE_INFINITY
    for (const surface of surfaces) {
      minContrast = Math.min(minContrast, contrastFromLuminance(entry.luminance, surface))
    }
    if (minContrast === Number.POSITIVE_INFINITY) minContrast = 21
    const distance = rgbDistance(source, entry.rgb)
    if (minContrast >= minimum && distance < bestDistance) {
      bestDistance = distance
      best = entry.color
    }
    if (
      minContrast > fallbackContrast ||
      (minContrast === fallbackContrast && distance < fallbackDistance)
    ) {
      fallbackContrast = minContrast
      fallbackDistance = distance
      fallback = entry.color
    }
  }
  return best ?? fallback
}

/** Map a hex color to the nearest color a 256/16-color terminal can show. */
export function degradeColor(color: string, depth: "256" | "16"): string {
  const source = rgb(color)
  if (!source) return color
  let best = color
  let distance = Number.POSITIVE_INFINITY
  for (const entry of palettes[depth]) {
    const delta = rgbDistance(source, entry.rgb)
    if (delta < distance) {
      distance = delta
      best = entry.color
    }
  }
  return best
}

type ThemeColorKey = Exclude<keyof Theme, "name" | "dark">
type SurfaceKey =
  | "background"
  | "panel"
  | "panelAlt"
  | "selection"
  | "diffAddedBg"
  | "diffRemovedBg"
  | "diffHunkBg"

const themeColorKeys: ThemeColorKey[] = [
  "background",
  "panel",
  "panelAlt",
  "border",
  "borderFocus",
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
  "diffAddedBg",
  "diffRemovedBg",
  "selection",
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
  "diffHunkBg",
  "diffHunkText",
  "diffMetaText",
  "onAccent",
  "onWarning",
]

const surfaceKeys: SurfaceKey[] = [
  "background",
  "panel",
  "panelAlt",
  "selection",
  "diffAddedBg",
  "diffRemovedBg",
  "diffHunkBg",
]
const surfaceKeySet = new Set<ThemeColorKey>(surfaceKeys)

export function degradeTheme(theme: Theme, depth: "truecolor" | "256" | "16"): Theme {
  if (depth === "truecolor") return theme
  const result: Theme = { ...theme }
  const degraded: Partial<Record<ThemeColorKey, string>> = {}

  const quantizeSurface = (
    key: SurfaceKey,
    others: SurfaceKey[] = [],
    preserveHue = false,
  ): void => {
    const raw = theme[key]
    if (typeof raw !== "string") return
    const source = rgb(raw)
    if (!source) return
    const excluded = new Set<string>()
    for (const other of others) {
      const otherSource = theme[other]
      const otherDegraded = degraded[other]
      if (
        typeof otherSource === "string" &&
        typeof otherDegraded === "string" &&
        raw !== otherSource
      ) {
        excluded.add(otherDegraded)
      }
    }
    const value = pickSurfaceColor(depth, source, luminanceOf(source), excluded, preserveHue)
    result[key] = value
    degraded[key] = value
  }

  quantizeSurface("panel")
  quantizeSurface("background")
  quantizeSurface("panelAlt", ["panel"])
  quantizeSurface("diffAddedBg", ["panel", "panelAlt"], true)
  quantizeSurface("diffRemovedBg", ["panel", "panelAlt", "diffAddedBg"], true)
  quantizeSurface("selection", ["panel", "panelAlt", "diffAddedBg", "diffRemovedBg"], true)
  quantizeSurface("diffHunkBg", ["panel"])

  const surfaceLuminances: number[] = []
  for (const key of surfaceKeys) {
    const value = result[key]
    if (typeof value !== "string") continue
    const luminance = relativeLuminance(value)
    if (luminance === null) continue
    if (!surfaceLuminances.some((existing) => Math.abs(existing - luminance) < 1e-12)) {
      surfaceLuminances.push(luminance)
    }
  }

  for (const key of themeColorKeys) {
    if (surfaceKeySet.has(key) || key === "onAccent" || key === "onWarning") continue
    const raw = theme[key]
    if (typeof raw !== "string") continue
    const source = rgb(raw)
    if (!source) continue
    const minimum = key === "border" || key === "borderFocus" ? 3 : 4.5
    result[key] = pickReadableColor(depth, source, surfaceLuminances, minimum)
  }

  for (const [key, backgroundKey] of [
    ["onAccent", "accent"],
    ["onWarning", "warning"],
  ] as const) {
    const raw = theme[key]
    if (typeof raw !== "string") continue
    const source = rgb(raw)
    if (!source) continue
    const background = result[backgroundKey]
    const backgroundLuminance =
      typeof background === "string" ? relativeLuminance(background) : null
    result[key] = pickReadableColor(
      depth,
      source,
      backgroundLuminance === null ? [] : [backgroundLuminance],
      4.5,
    )
  }

  return result
}

function themeDirectories(home: string, workspace: string): string[] {
  return [join(home, "harness", "themes"), join(workspace, ".siwah", "themes")]
}

function readCustomTheme(path: string): Theme | null {
  try {
    const raw = JSON.parse(readFileSync(path, "utf8")) as {
      name?: unknown
      dark?: unknown
      colors?: unknown
    }
    const name =
      typeof raw.name === "string" && raw.name.trim()
        ? raw.name.trim()
        : basename(path).replace(/\.json$/i, "")
    if (!name || name.includes("/")) return null
    if (!raw.colors || typeof raw.colors !== "object" || Array.isArray(raw.colors)) return null
    const dark = typeof raw.dark === "boolean" ? raw.dark : true
    const base = dark ? themes["siwah-dark"] : themes["siwah-light"]
    const colors = raw.colors as Record<string, unknown>
    const resolved: Theme = { ...base, name, dark }
    let changed = false
    for (const key of themeColorKeys) {
      const value = colors[key]
      if (typeof value !== "string") continue
      if (value !== "transparent" && !/^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(value)) continue
      resolved[key] = value
      changed = true
    }
    return changed ? resolved : null
  } catch {
    return null
  }
}

/**
 * Load user and project theme files. A project theme wins over a user theme
 * with the same name; built-in themes are used only when no custom theme
 * matches.
 */
export function customThemes(
  home = process.env.SIWAH_HOME ?? join(homedir(), ".siwah"),
  workspace = process.env.SIWAH_WORKSPACE ?? process.cwd(),
): Map<string, Theme> {
  const result = new Map<string, Theme>()
  for (const directory of themeDirectories(home, workspace)) {
    if (!existsSync(directory)) continue
    let entries: string[] = []
    try {
      entries = readdirSync(directory).filter((name) => name.toLowerCase().endsWith(".json"))
    } catch {
      continue
    }
    for (const entry of entries.sort()) {
      const theme = readCustomTheme(join(directory, entry))
      if (theme) result.set(theme.name, theme)
    }
  }
  return result
}

export function availableThemes(
  home = process.env.SIWAH_HOME ?? join(homedir(), ".siwah"),
  workspace = process.env.SIWAH_WORKSPACE ?? process.cwd(),
): ThemeName[] {
  const custom = customThemes(home, workspace)
  return [...themeNames.filter((name) => !custom.has(name)), ...custom.keys()]
}

export function availableThemesFor(workspace: string): ThemeName[] {
  return availableThemes(process.env.SIWAH_HOME ?? join(homedir(), ".siwah"), workspace)
}

export function resolveTheme(
  name?: string,
  noColor = process.env.NO_COLOR !== undefined,
  workspace = process.env.SIWAH_WORKSPACE ?? process.cwd(),
): Theme {
  if (noColor) return themes.mono
  if (name) {
    const home = process.env.SIWAH_HOME ?? join(homedir(), ".siwah")
    const custom = customThemes(home, workspace).get(name)
    if (custom) return degradeTheme(custom, colorDepth())
  }
  const base =
    name && themeNames.includes(name as BuiltinThemeName)
      ? themes[name as BuiltinThemeName]
      : process.env.SIWAH_THEME === "light"
        ? themes["siwah-light"]
        : themes["siwah-dark"]
  return degradeTheme(base, colorDepth())
}

/** Un-degraded palette for tests and palette inspection. */
export function baseTheme(name: BuiltinThemeName): Theme {
  return themes[name]
}

function colorDepth(): "truecolor" | "256" | "16" {
  if (process.env.NO_COLOR !== undefined) return "16"
  const colorterm = (process.env.COLORTERM ?? "").toLowerCase()
  if (colorterm.includes("truecolor") || colorterm.includes("24bit")) return "truecolor"
  const term = (process.env.TERM ?? "").toLowerCase()
  if (
    term.includes("truecolor") ||
    term.includes("24bit") ||
    term.includes("direct") ||
    term.includes("kitty") ||
    term.includes("wezterm") ||
    term.includes("alacritty") ||
    term.includes("ghostty") ||
    term.includes("foot") ||
    term.includes("rio") ||
    term.includes("contour")
  ) {
    return "truecolor"
  }
  const program = (process.env.TERM_PROGRAM ?? "").toLowerCase()
  if (
    ["iterm.app", "wezterm", "ghostty", "kitty", "alacritty", "rio", "contour"].includes(program)
  ) {
    return "truecolor"
  }
  if (term === "dumb" || term === "") return "256"
  if (term.includes("256color") || term.includes("xterm")) return "256"
  return "16"
}
