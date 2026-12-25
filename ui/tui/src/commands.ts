/** Slash commands, fuzzy matching, and keybinding descriptions. */

export type Command = {
  name: string
  description: string
}

export const commands: Command[] = [
  { name: "/connect", description: "Connect a provider and store an API key" },
  { name: "/models", description: "Choose the active model" },
  {
    name: "/sessions",
    description: "Browse current-project sessions (Tab: all)",
  },
  { name: "/tree", description: "Browse conversation branches and fork lineage" },
  { name: "/summary", description: "Summarize the current conversation branch" },
  { name: "/new", description: "Start a new session" },
  { name: "/turns", description: "Jump to a previous chat or restore its files" },
  { name: "/checkpoints", description: "Browse workspace recovery checkpoints" },
  { name: "/find", description: "Find text, files, or tool output in this session" },
  { name: "/fork", description: "Fork the current session" },
  {
    name: "/export",
    description: "Preview and save this session as Markdown, JSON, JSONL, HTML, or a patch",
  },
  { name: "/handoff", description: "Prepare a summary to continue this task elsewhere" },
  { name: "/undo", description: "Restore the previous checkpoint" },
  {
    name: "/rewind",
    description: "Restore a checkpoint (optional step count)",
  },
  { name: "/plan", description: "Switch to read-only plan mode" },
  { name: "/build", description: "Switch to build mode" },
  {
    name: "/effort",
    description: "Choose reasoning effort for this model",
  },
  {
    name: "/permissions",
    description: "Cycle ask, auto-edit, and yolo permission modes (AUTO badge in yolo)",
  },
  { name: "/reasoning", description: "Show or hide model reasoning" },
  { name: "/todos", description: "Open the full task plan" },
  {
    name: "/tools",
    description: "Expand or collapse the latest tool group's output",
  },
  { name: "/execute-plan", description: "Read .siwah/plan.md and execute it" },
  { name: "/compact", description: "Compact the session context" },
  { name: "/cost", description: "Show session token and allowance usage" },
  { name: "/context", description: "Break down the current context window by section" },
  { name: "/skills", description: "List harness skills" },
  { name: "/learned", description: "Show learned skills, lessons, and evolution state" },
  { name: "/memory", description: "Show layered memory" },
  { name: "/mcp", description: "List MCP servers and reconnect one" },
  { name: "/agents", description: "Show the team task board and members" },
  { name: "/evolve", description: "Show the evolution timeline" },
  {
    name: "/update",
    description: "Check GitHub and install a newer siwah version",
  },
  {
    name: "/rollback",
    description: "Roll back the harness to a previous tag",
  },
  { name: "/pause", description: "Pause automatic evolution" },
  { name: "/resume", description: "Resume automatic evolution" },
  { name: "/theme", description: "Choose a theme" },
  {
    name: "/init",
    description: "Create or update AGENTS.md with the agent",
  },
  { name: "/timing", description: "Inspect where the last task spent its time" },
  { name: "/pending", description: "Recover unapplied corrections and legacy pending inputs" },
  { name: "/changes", description: "Review file diffs for the latest turn or workspace" },
  {
    name: "/review",
    description: "Review uncommitted changes, a commit, branch, or PR",
  },
  { name: "/learn", description: "Turn this session into a reusable skill or lesson" },
  { name: "/doctor", description: "Show daemon and provider status" },
  { name: "/help", description: "Show keybindings and commands" },
  { name: "/paste-image", description: "Attach an image from the clipboard" },
  { name: "/quit", description: "Exit siwah" },
]

export function fuzzyMatch(query: string, value: string): number {
  const needle = query.toLowerCase().trim()
  if (!needle) return 1
  const haystack = value.toLowerCase()
  let score = 0
  let cursor = 0
  let streak = 0
  for (const char of needle) {
    const found = haystack.indexOf(char, cursor)
    if (found < 0) return -1
    score += 1
    if (found === cursor) {
      streak += 1
      score += streak * 2
    } else {
      streak = 0
    }
    if (found === 0 || haystack[found - 1] === "/" || haystack[found - 1] === "-") {
      score += 3
    }
    cursor = found + 1
  }
  return score + Math.max(0, 10 - haystack.length) / 10
}

/** Built-in names win over custom duplicates, matching the command dispatcher. */
export function commandCatalog(extra: Command[] = []): Command[] {
  const seen = new Set<string>()
  return [...commands, ...extra].filter((command) => {
    const key = command.name.toLowerCase()
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

/** Explicit palette search: prefer name matches, then descriptions. */
export function searchCommands(query: string, extra: Command[] = []): Command[] {
  const clean = query.trim().replace(/^\/+/, "")
  const all = commandCatalog(extra)
  if (!clean) return all
  return all
    .map((command) => ({
      command,
      nameScore: fuzzyMatch(clean, command.name.replace(/^\//, "")),
      detailScore: fuzzyMatch(clean, command.description),
    }))
    .filter((item) => item.nameScore >= 0 || item.detailScore >= 0)
    .sort(
      (a, b) =>
        Number(b.nameScore >= 0) - Number(a.nameScore >= 0) ||
        b.nameScore - a.nameScore ||
        b.detailScore - a.detailScore,
    )
    .map((item) => item.command)
}

export function filterCommands(query: string, extra: Command[] = []): Command[] {
  const clean = query.trim().replace(/^\/+/, "")
  const all = commandCatalog(extra)
  if (!clean) return all
  return all
    .map((command) => ({
      command,
      score: fuzzyMatch(clean, command.name.replace(/^\//, "")),
    }))
    .filter((item) => item.score >= 0)
    .sort((left, right) => right.score - left.score)
    .map((item) => item.command)
}

export function filterFiles(query: string, files: string[], limit = 12): string[] {
  return files
    .map((file) => ({ file, score: fuzzyMatch(query, file) }))
    .filter((item) => item.score >= 0)
    .sort((left, right) => right.score - left.score)
    .slice(0, limit)
    .map((item) => item.file)
}

export const helpText = `siwah TUI

Prompt
  Enter          send; redirect the active run if already running
  Shift+Enter    newline (Ctrl+N is the portable fallback; Alt+Enter and \\+Enter also work)
  Esc            cancel generation / close dialog
  Esc Esc        rewind to the previous checkpoint
  Tab            build <-> plan mode
  Ctrl+P         command palette
  Ctrl+R         prompt history
  Ctrl+C         copy selection (/quit exits siwah)
  ?              help (empty prompt)
  /effort        choose reasoning effort for the current model
  /init          agent reads the repo and updates AGENTS.md
  /changes       review latest turn diffs (use workspace for Git changes)
  /review        review uncommitted changes, a commit, branch, or PR
  /permissions   cycle ask -> auto-edit -> yolo (AUTO badge in yolo)
  /reasoning     show or hide model reasoning
  /context       break down the current context window
  /summary       summarize the current conversation branch
  /update        check GitHub and install a newer version
  /quit          exit siwah

Prompt prefixes
  /              command palette
  /skill:NAME    load a skill's instructions and optional request
  @              fuzzy file/directory completion
  !              run a shell command directly
  #              append a quick memory note

Sessions
  /sessions      current project; Tab in the list toggles all projects
  /new           start a session in the current project
  /turns         jump to the start of a previous chat
  /find          search the current transcript
  Ctrl+End       jump to the latest message
  PageUp/Down    scroll transcript without leaving the prompt
  Ctrl+O         expand/collapse the latest tool group's output (/tools)

Panels
  /sessions /models /cost /evolve /checkpoints
  /skills /memory /mcp /agents /connect /doctor /theme

Evolution
  /pause /resume  stop or resume automatic evolution
  /rollback [tag] restore the harness to a previous tag

Layout
  tui.json layout         next (default) or classic
  SIWAH_TUI_LAYOUT=classic  use the classic layout for one launch`

export type KeyAction =
  | "palette"
  | "history"
  | "help"
  | "mode"
  | "cancel"
  | "copy"
  | "jumpLatest"
  | "pageUp"
  | "pageDown"
  | "toolDetails"

export const defaultKeybinds: Record<KeyAction, string> = {
  pageUp: "pageup",
  pageDown: "pagedown",
  toolDetails: "ctrl+o",
  palette: "ctrl+p",
  history: "ctrl+r",
  help: "?",
  mode: "tab",
  cancel: "escape",
  copy: "ctrl+c",
  jumpLatest: "ctrl+end",
}

const bindingKeyLabels: Record<string, string> = {
  escape: "Esc",
  esc: "Esc",
  return: "Enter",
  enter: "Enter",
  tab: "Tab",
  space: "Space",
  backspace: "Backspace",
  delete: "Delete",
  del: "Delete",
  insert: "Insert",
  pageup: "PageUp",
  pagedown: "PageDown",
  home: "Home",
  end: "End",
  up: "↑",
  down: "↓",
  left: "←",
  right: "→",
}

/** Human-readable key binding label, e.g. "escape" -> "Esc", "ctrl+c" -> "Ctrl+C". */
export function formatBinding(value: string): string {
  const cleaned = value.trim()
  if (!cleaned) return ""
  const parts = cleaned.toLowerCase().split("+")
  const key = parts.pop() ?? ""
  const modifiers = parts
    .filter(Boolean)
    .map((part) => (part === "ctrl" ? "Ctrl" : part[0]?.toUpperCase() + part.slice(1)))
  const keyLabel =
    bindingKeyLabels[key] ??
    (key.length === 1 ? key.toUpperCase() : key ? key[0]?.toUpperCase() + key.slice(1) : "")
  return [...modifiers, keyLabel].filter(Boolean).join("+")
}

export function bindingMatches(
  key: { name: string; ctrl?: boolean; shift?: boolean; meta?: boolean },
  binding: string,
): boolean {
  const parts = binding.toLowerCase().split("+")
  const name = parts.pop() ?? ""
  const ctrl = parts.includes("ctrl")
  const shift = parts.includes("shift")
  const alt = parts.includes("alt") || parts.includes("meta")
  return (
    key.name.toLowerCase() === name &&
    Boolean(key.ctrl) === ctrl &&
    Boolean(key.shift) === shift &&
    Boolean(key.meta) === alt
  )
}

function splitArguments(text: string): string[] {
  const values: string[] = []
  let current = ""
  let quote: '"' | "'" | null = null
  let escaped = false
  for (const character of text) {
    if (escaped) {
      current += character
      escaped = false
      continue
    }
    if (character === "\\" && quote !== "'") {
      escaped = true
      continue
    }
    if (quote) {
      if (character === quote) quote = null
      else current += character
      continue
    }
    if (character === '"' || character === "'") {
      quote = character
      continue
    }
    if (/\s/.test(character)) {
      if (current) values.push(current)
      current = ""
      continue
    }
    current += character
  }
  if (current) values.push(current)
  return values
}

const argumentToken =
  /\$\{@(?::-([^}]*)|:(\d+)(?::(\d+))?)\}|\$\{(\d+)(?::-([^}]*))?\}|\$(ARGUMENTS|@)|\$([1-9])/g

/** Expand command arguments with the same rules as the Python command loader. */
export function renderCommandBody(body: string, argumentsText: string): string {
  const args = splitArguments(argumentsText)
  if (!argumentToken.test(body)) {
    return argumentsText ? `${body.trimEnd()}\n\n${argumentsText}` : body
  }
  argumentToken.lastIndex = 0
  return body.replace(
    argumentToken,
    (
      match,
      allDefault?: string,
      start?: string,
      length?: string,
      index?: string,
      indexDefault?: string,
      keyword?: string,
      single?: string,
    ) => {
      if (allDefault !== undefined) return args.length > 0 ? args.join(" ") : allDefault
      if (start !== undefined) {
        const first = Math.max(1, Number(start))
        let selected = args.slice(first - 1)
        if (length !== undefined) selected = selected.slice(0, Math.max(0, Number(length)))
        return selected.join(" ")
      }
      if (index !== undefined) {
        const position = Number(index)
        return position <= args.length ? (args[position - 1] ?? "") : (indexDefault ?? "")
      }
      if (keyword !== undefined) return args.join(" ")
      if (single !== undefined) {
        const position = Number(single)
        return position <= args.length ? (args[position - 1] ?? "") : ""
      }
      return match
    },
  )
}
