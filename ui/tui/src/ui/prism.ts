export type MarkdownRow = { text: string; code: boolean; lang?: string; fenceId?: number }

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
  let fenceId = 0
  const rows: MarkdownRow[] = []
  for (const line of content.replace(/\r\n/g, "\n").split("\n")) {
    const marker = /^\s*(`{3,}|~{3,})(.*)$/.exec(line)
    if (marker) {
      const delimiter = marker[1]!
      const rest = marker[2] ?? ""
      if (fence === null) {
        fence = delimiter
        language = normalizeLanguage(rest.trim().split(/\s+/, 1)[0])
        fenceId += 1
        continue
      }
      if (delimiter[0] === fence[0] && delimiter.length >= fence.length && !rest.trim()) {
        fence = null
        continue
      }
    }
    rows.push(
      fence === null
        ? { text: line, code: false }
        : { text: line, code: true, lang: language, fenceId },
    )
  }
  return rows
}

type PrismTheme = {
  name: string
  dark: boolean
  text: string
  accent: string
  success: string
  dim: string
  warning: string
  muted: string
  accentAlt: string
  user: string
}

/** Rich syntax colors are scoped to Obsidian Dark; other themes retain their own tokens. */
export function prismColor(theme: PrismTheme, kind: string): string {
  const prism = theme.name === "obsidian-dark" && theme.dark
  switch (kind) {
    case "keyword":
      return prism ? "#C6A0DA" : theme.accent
    case "string":
      return theme.success
    case "comment":
      return theme.dim
    case "number":
      return prism ? "#F5A97F" : theme.warning
    case "function":
      return prism ? "#8AADF4" : theme.user
    case "type":
      return prism ? "#8BD5CA" : theme.accentAlt
    case "punctuation":
      return theme.muted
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
