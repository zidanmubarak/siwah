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
}

export function terminalAction(name: string, edited = false, shell = false): string {
  if (shell || name === "bash") return "$"
  if (edited && name !== "edit_notebook") return "Edit"
  return Object.hasOwn(actions, name) ? actions[name] : name
}

export function terminalStatus(status: TerminalToolStatus) {
  switch (status) {
    case "running":
      return { symbol: "○", tone: "accent" } as const
    case "ok":
      return { symbol: "✓", tone: "success" } as const
    case "error":
      return { symbol: "×", tone: "error" } as const
    case "cancelled":
      return { symbol: "⊘", tone: "warning" } as const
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
