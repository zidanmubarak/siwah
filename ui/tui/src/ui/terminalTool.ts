import { sanitizeTerminalText } from "../terminalText"

/** Presentation only: backend tool names and statuses remain unchanged. */
export type TerminalToolStatus = "running" | "ok" | "error" | "cancelled" | "skipped"

const actions: Record<string, string> = {
  read_file: "Read",
  write_file: "Write",
  edit_file: "Edit",
  read_notebook: "Read notebook",
  edit_notebook: "Edit notebook",
  grep: "Search",
  glob: "Find",
  list_dir: "List",
  repo_map: "Explore",
  web_search: "Search web",
  view_image: "View image",
  read_pdf: "Read PDF",
  browser: "Browse",
  team: "Team",
  execute_code: "Code",
}

const fileTargets = new Set([
  "read_file",
  "write_file",
  "edit_file",
  "read_notebook",
  "edit_notebook",
  "list_dir",
  "view_image",
  "read_pdf",
  "lsp_diagnostics",
  "lsp_definition",
  "lsp_hover",
  "lsp_rename",
])

export function terminalAction(name: string, edited = false, shell = false): string {
  if (shell || name === "bash") return "$"
  if (edited && name !== "edit_notebook") return "Edit"
  return Object.hasOwn(actions, name) ? actions[name] : name
}

/** File-target tools keep their tail visible when the path is clipped. */
export function terminalFileTarget(name: string): boolean {
  return fileTargets.has(name)
}

export function terminalStatus(status: TerminalToolStatus) {
  switch (status) {
    case "running":
      return { symbol: "◌", tone: "accent" } as const
    case "ok":
      return { symbol: "●", tone: "success" } as const
    case "error":
      return { symbol: "×", tone: "error" } as const
    case "cancelled":
      return { symbol: "!", tone: "warning" } as const
    case "skipped":
      return { symbol: "–", tone: "dim" } as const
  }
}

export function terminalDuration(
  value: number | null | undefined,
  status: TerminalToolStatus,
): string {
  if (
    value == null ||
    !Number.isFinite(value) ||
    value < 0 ||
    status === "running" ||
    status === "skipped"
  )
    return ""
  return value < 1000 ? `${Math.round(value)}ms` : `${(value / 1000).toFixed(1)}s`
}

/** Keep shell commands quiet in the ledger, independent of terminal width. */
export const LEDGER_SHELL_PREVIEW_CELLS = 52

/** Display only: replace a leading cd with a compact directory prefix. Never rewrite the executed command. */
export function ledgerShellPreview(command: string, cwd?: string): string {
  const match =
    /^cd[ \t]+(?:--[ \t]+)?(?:"([^"\r\n$`\\!]+)"|'([^'\r\n]+)'|([^\s"'`$;&|<>()[\]{}*?\\!]+))[ \t]*&&[ \t]*(.+)$/s.exec(
      command,
    )
  if (!match) return command
  const path = match[1] ?? match[2] ?? match[3]
  const rest = match[4]
  if (!path || !rest?.trim()) return command
  const absolute = /^(?:\/|[A-Za-z]:[\\/])/.test(path)
  if (absolute) {
    const windows = /^[A-Za-z]:[\\/]/.test(cwd ?? "") || /^[A-Za-z]:[\\/]/.test(path)
    const normalize = (value: string) => {
      const slash = windows
        ? value.replace(/\\/g, "/").replace(/^\/([A-Za-z])(?=\/)/, "$1:")
        : value
      const trimmed = slash.replace(/\/+$/, "") || "/"
      return windows ? trimmed.toLowerCase() : trimmed
    }
    if (cwd && normalize(path) === normalize(cwd)) return rest
    // Keep a different/unknown directory visible, but never let a long path hide the command.
    const parts = path.replace(/\\/g, "/").replace(/\/+$/, "").split("/")
    const leaf = parts[parts.length - 1]
    const short = leaf && leaf.length <= 16 ? `…/${leaf}` : "…"
    return `${short} › ${rest}`
  }
  if (path.startsWith(".") || path.includes("/.") || /[\\*?[\]]/.test(path)) return command
  const short = path.replace(/\/+$/, "")
  return short ? `${short} › ${rest}` : command
}

export function ledgerAction(action: string, toolName: string): string {
  return action === "$" ? "bash" : action === toolName ? action : action.toLowerCase()
}

export function ledgerColumns(width: number, actionCells: number, reservedCells: number) {
  // One status cell and two gaps between status, action and target.
  const available = Math.max(0, Math.floor(width) - 3 - reservedCells)
  const action = Math.min(
    Math.max(0, Math.floor(available / 3)),
    Math.max(7, Math.min(16, actionCells)),
  )
  return { action, target: Math.max(0, available - action) }
}

/** Select an actual diagnostic, not a generated explanation of the failure. */
export function terminalErrorExcerpt(error: string | null, output: readonly string[]): string {
  const errors = sanitizeTerminalText(error ?? "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  const tail = output
    .slice(-80)
    .map((line) => sanitizeTerminalText(line).trim())
    .filter(Boolean)
  const diagnostic = (line: string) =>
    /(?:\b[\w.]*Error:|\bException:|\b(?:error|fatal|failed)(?:\s+[A-Z]+\d+)?\s*:)/i.test(line)
  return sanitizeTerminalText(
    (
      [...errors].reverse().find(diagnostic) ??
      [...tail].reverse().find(diagnostic) ??
      errors[0] ??
      tail[tail.length - 1] ??
      ""
    ).replace(/[\r\n\t]/g, " "),
  )
}
