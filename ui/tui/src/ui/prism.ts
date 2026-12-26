import type { ThemeColor } from "../theme"

export type MarkdownRow = {
  text: string
  code: boolean
  lang?: string
  label?: string
  fenceId?: number
  emptyFence?: boolean
}

const aliases: Record<string, string> = {
  py: "python",
  python3: "python",
  js: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  ts: "typescript",
  jsx: "javascriptreact",
  tsx: "typescriptreact",
  sh: "bash",
  shell: "bash",
  zsh: "bash",
  yml: "yaml",
  md: "markdown",
  txt: "text",
}

export function normalizeLanguage(value?: string): string {
  const name = value?.trim().toLowerCase() || "text"
  return Object.hasOwn(aliases, name) ? aliases[name] : name
}

/** Fence identity prevents adjacent snippets (even in the same language) merging. */
export function classifyMarkdown(content: string): MarkdownRow[] {
  let fence: string | null = null
  let language = "text"
  let label: string | undefined
  let fenceId = 0
  let fenceRows = 0
  const rows: MarkdownRow[] = []
  const emitEmptyFence = () => {
    rows.push({
      text: "",
      code: true,
      lang: language,
      ...(label === undefined ? {} : { label }),
      fenceId,
      emptyFence: true,
    })
  }
  for (const line of content.replace(/\r\n/g, "\n").split("\n")) {
    const marker = /^\s*(`{3,}|~{3,})(.*)$/.exec(line)
    if (marker) {
      const delimiter = marker[1]
      if (!delimiter) continue
      const rest = marker[2] ?? ""
      if (fence === null) {
        fence = delimiter
        const rawLabel = rest.trim().split(/\s+/, 1)[0] ?? ""
        label = rawLabel || undefined
        language = normalizeLanguage(rawLabel)
        fenceId += 1
        fenceRows = 0
        continue
      }
      if (delimiter[0] === fence[0] && delimiter.length >= fence.length && !rest.trim()) {
        if (fenceRows === 0) emitEmptyFence()
        fence = null
        label = undefined
        fenceRows = 0
        continue
      }
    }
    if (fence === null) {
      rows.push({ text: line, code: false })
    } else {
      fenceRows += 1
      rows.push({
        text: line,
        code: true,
        lang: language,
        ...(label === undefined ? {} : { label }),
        fenceId,
      })
    }
  }
  if (fence !== null && fenceRows === 0) emitEmptyFence()
  return rows
}

export type PrismTheme = {
  name?: string
  dark?: boolean
  text: ThemeColor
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
}

/** Syntax highlighting reads the active theme's explicit syntax tokens. */
export function prismColor(theme: PrismTheme, kind: string): ThemeColor {
  switch (kind) {
    case "keyword":
      return theme.syntaxKeyword
    case "string":
      return theme.syntaxString
    case "number":
      return theme.syntaxNumber
    case "function":
      return theme.syntaxFunction
    case "type":
      return theme.syntaxType
    case "comment":
      return theme.syntaxComment
    case "punctuation":
      return theme.syntaxPunctuation
    default:
      return theme.text
  }
}

export type DiffMode = "auto" | "unified" | "split"
export function diffLayout(
  mode: DiffMode,
  terminalWidth: number,
  contentWidth: number,
): "unified" | "split" {
  if (mode === "unified" || contentWidth < 100) return "unified"
  return mode === "split" || terminalWidth >= 120 ? "split" : "unified"
}
export function nextDiffMode(mode: DiffMode): DiffMode {
  return mode === "auto" ? "unified" : mode === "unified" ? "split" : "auto"
}
export function diffModeLabel(mode: DiffMode, terminalWidth: number, contentWidth: number): string {
  const layout = diffLayout(mode, terminalWidth, contentWidth)
  if (mode === layout) return layout
  if (mode === "auto") return `${layout} · auto`
  if (mode === "split" && layout === "unified") return `${layout} · split needs ≥100 cols`
  return layout
}
