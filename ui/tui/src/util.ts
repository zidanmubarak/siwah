import { execFileSync } from "node:child_process"
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { basename, dirname, join, resolve } from "node:path"

export function formatTokens(value: number | null | undefined): string {
  if (value === null || value === undefined) return "0"
  if (value >= 1_000_000) {
    const millions = value / 1_000_000
    return `${Number.isInteger(millions) ? millions : millions.toFixed(1)}M`
  }
  if (value >= 1_000) {
    const thousands = value / 1_000
    return `${Number.isInteger(thousands) ? thousands : thousands.toFixed(1)}k`
  }
  return String(value)
}

export function formatAllowance(value: number | null | undefined): string {
  if (value === null || value === undefined) return "$0.000000"
  return `$${value.toFixed(6)}`
}

const graphemes = new Intl.Segmenter(undefined, { granularity: "grapheme" })

/** Clip by terminal cells without splitting CJK, emoji or combining sequences. */
export function clipCells(value: string, width: number, tail = false): string {
  if (width <= 0) return ""
  if (Bun.stringWidth(value) <= width) return value
  const parts = Array.from(graphemes.segment(value), (part) => part.segment)
  if (tail) parts.reverse()
  let result = ""
  let used = 1 // ellipsis
  for (const part of parts) {
    const size = Bun.stringWidth(part)
    if (used + size > width) break
    result = tail ? part + result : result + part
    used += size
  }
  return tail ? `…${result}` : `${result}…`
}

export function projectName(cwd: string): string {
  return basename(cwd) || cwd
}

export function fileType(path: string): string {
  const extension = path.split(".").pop()?.toLowerCase()
  const known: Record<string, string> = {
    py: "python",
    js: "javascript",
    jsx: "javascript",
    ts: "typescript",
    tsx: "typescriptreact",
    md: "markdown",
    zig: "zig",
    json: "json",
    toml: "toml",
    sh: "bash",
    bash: "bash",
  }
  return extension ? (known[extension] ?? extension) : "text"
}

export function gitBranch(cwd: string): string {
  try {
    return execFileSync("git", ["-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"], {
      encoding: "utf8",
      timeout: 1500,
      stdio: ["ignore", "pipe", "ignore"],
    }).trim()
  } catch {
    return "no-git"
  }
}

export function gitDirty(cwd: string): boolean {
  try {
    const output = execFileSync(
      "git",
      ["-C", cwd, "status", "--porcelain", "--untracked-files=no"],
      {
        encoding: "utf8",
        timeout: 1500,
        stdio: ["ignore", "pipe", "ignore"],
      },
    )
    return output.trim().length > 0
  } catch {
    return false
  }
}

export function lineCount(value: string): number {
  return value === "" ? 0 : value.split("\n").length
}

export function clipLines(value: string, maxLines: number): string {
  const lines = value.split("\n")
  if (lines.length <= maxLines) return value
  return `${lines.slice(0, maxLines).join("\n")}\n… ${lines.length - maxLines} more lines`
}

export function ellipsis(value: string, max: number): string {
  if (max <= 1) return "…"
  if (value.length <= max) return value
  return `${value.slice(0, max - 1)}…`
}

export function previewLines(value: string, maxLines = 8): { lines: string[]; hidden: number } {
  const lines = value === "" ? [] : value.split("\n")
  if (lines.length <= maxLines) return { lines, hidden: 0 }
  return { lines: lines.slice(0, maxLines), hidden: lines.length - maxLines }
}

const ARGUMENT_SUMMARY_LIMIT = 500
const PATH_SUMMARY_TOOLS = new Set([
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
const PRIMARY_SUMMARY_FIELDS = [
  "description",
  "title",
  "name",
  "query",
  "pattern",
  "path",
  "url",
  "id",
  "command",
]
const EXTRA_SUMMARY_FIELDS = ["handle", "file_path", "uri", "ref", "selector", "server", "tool"]
const PRIMARY_SUMMARY_TOOLS = new Set([
  "memory_write",
  "profile_write",
  "profile_read",
  "memory_review",
  "skill_list",
  "skill_manage",
  "skill_view",
  "recall",
  "lesson_write",
  "lesson_search",
  "mcp",
  "mcp_resources",
  "mcp_prompts",
  "symbols",
  "refs",
  "repo_map",
  "glob",
  "grep",
  "web_search",
  "web_fetch",
  "browser",
  "tool_output",
])

function summaryText(value: unknown): string {
  return typeof value === "string" ? value.trim() : ""
}

function summaryScalar(value: unknown): string {
  if (typeof value === "boolean") return value ? "true" : "false"
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : ""
  if (typeof value === "string") return value.trim().replace(/\s+/g, " ")
  return ""
}

function firstSummaryField(value: Record<string, unknown>, fields: readonly string[]): string {
  for (const field of fields) {
    const text = summaryText(value[field])
    if (text) return text
  }
  return ""
}

function compactArgumentsSummary(value: Record<string, unknown>): string {
  const entries: string[] = []
  for (const [key, item] of Object.entries(value)) {
    const scalar = summaryScalar(item)
    if (!scalar) continue
    entries.push(`${key}=${scalar}`)
    if (entries.length === 3) break
  }
  return entries.join(" · ")
}

function finishArgumentsSummary(value: string): string {
  const text = value.trim()
  return text.length <= ARGUMENT_SUMMARY_LIMIT
    ? text
    : `${text.slice(0, ARGUMENT_SUMMARY_LIMIT - 1)}…`
}

function firstSummaryLine(value: unknown): string {
  const text = summaryText(value)
  if (!text) return ""
  return (text.split(/\r?\n/, 1)[0] ?? "").trim()
}

function taskArgumentsSummary(value: Record<string, unknown>): string {
  const tasks = value.tasks
  if (Array.isArray(tasks) && tasks.length > 0) {
    const roles: string[] = []
    for (const item of tasks) {
      if (!item || typeof item !== "object" || Array.isArray(item)) continue
      const role = summaryText((item as Record<string, unknown>).subagent_type)
      if (role) roles.push(role)
    }
    const label = `${tasks.length} ${tasks.length === 1 ? "task" : "tasks"}`
    return roles.length > 0 ? `${label} · ${roles.join(", ")}` : label
  }
  return [summaryText(value.subagent_type), summaryText(value.description)]
    .filter(Boolean)
    .join(" · ")
}

function todoArgumentsSummary(value: Record<string, unknown>): string {
  const parts: string[] = []
  const action = summaryText(value.action)
  if (action) parts.push(action)
  const items = value.items
  if (Array.isArray(items) && items.length > 0) {
    parts.push(`${items.length} ${items.length === 1 ? "item" : "items"}`)
  } else {
    const itemId = summaryText(value.id)
    if (itemId) parts.push(itemId)
  }
  return parts.join(" · ")
}

function askUserArgumentsSummary(value: Record<string, unknown>): string {
  const header = summaryText(value.header)
  if (header) return header
  const question = firstSummaryLine(value.question)
  if (question) return question
  const questions = value.questions
  if (
    Array.isArray(questions) &&
    questions.length > 0 &&
    questions[0] &&
    typeof questions[0] === "object" &&
    !Array.isArray(questions[0])
  ) {
    const first = questions[0] as Record<string, unknown>
    const firstHeader = summaryText(first.header)
    if (firstHeader) return firstHeader
    return firstSummaryLine(first.question)
  }
  return ""
}

function primaryArgumentsSummary(value: Record<string, unknown>): string {
  const target = firstSummaryField(value, [...PRIMARY_SUMMARY_FIELDS, ...EXTRA_SUMMARY_FIELDS])
  const action = summaryText(value.action)
  if (action && target && action !== target) return `${action} · ${target}`
  return target || action
}

/** Format parsed tool arguments as a short, human-readable label. */
export function formatToolArguments(name: string, value: Record<string, unknown>): string {
  const args: Record<string, unknown> =
    value && typeof value === "object" && !Array.isArray(value) ? value : {}
  if (PATH_SUMMARY_TOOLS.has(name)) {
    const path = summaryText(args.path)
    if (path) return finishArgumentsSummary(path)
  }
  if (name === "bash") {
    const command = typeof args.command === "string" ? args.command : ""
    if (command) {
      const workdir = summaryText(args.workdir)
      return finishArgumentsSummary(workdir ? `$ cd ${workdir} && ${command}` : `$ ${command}`)
    }
  }
  if (name === "execute_code") {
    const code = typeof args.code === "string" ? args.code : ""
    if (code) return finishArgumentsSummary((code.split(/\r?\n/, 1)[0] ?? "").slice(0, 80))
  }
  if (name === "task") return finishArgumentsSummary(taskArgumentsSummary(args))
  if (name === "todo") return finishArgumentsSummary(todoArgumentsSummary(args))
  if (name === "team") {
    for (const field of ["title", "name", "action"]) {
      const text = summaryText(args[field])
      if (text) return finishArgumentsSummary(text)
    }
    return ""
  }
  if (name === "jobs") {
    const action = summaryText(args.action)
    const jobId = summaryText(args.job_id) || summaryText(args.id)
    return finishArgumentsSummary([action, jobId].filter(Boolean).join(" · "))
  }
  if (name === "self_status") return ""
  if (name === "verify") return Object.keys(args).length > 0 ? "run checks" : ""
  if (name === "ask_user") return finishArgumentsSummary(askUserArgumentsSummary(args))
  if (PRIMARY_SUMMARY_TOOLS.has(name)) {
    const summary = primaryArgumentsSummary(args)
    if (summary) return finishArgumentsSummary(summary)
    return finishArgumentsSummary(compactArgumentsSummary(args))
  }
  if (Object.keys(args).length === 0) return ""
  const target = firstSummaryField(args, PRIMARY_SUMMARY_FIELDS)
  const action = summaryText(args.action)
  if (action && target && action !== target) {
    return finishArgumentsSummary(`${action} · ${target}`)
  }
  if (target) return finishArgumentsSummary(target)
  return finishArgumentsSummary(compactArgumentsSummary(args))
}

/** Turn a tool's raw JSON arguments into a short, human-readable label. */
export function toolCallSummary(name: string, summary: string): string {
  const raw = summary.trim()
  if (!raw) return ""
  try {
    const parsed: unknown = JSON.parse(raw)
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return formatToolArguments(name, parsed as Record<string, unknown>)
    }
  } catch {
    // Keep the backend summary when it is not valid JSON.
  }
  return raw
}

/** True when tool output looks like a unified diff, not ordinary text. */
export function isDiffLike(value: string): boolean {
  return value.includes("@@") && value.split("\n").some((line) => /^[-+][^-+]/.test(line))
}

/** Count added and removed lines in a unified diff. */
export function diffCounts(patch: string): { added: number; removed: number } {
  let added = 0
  let removed = 0
  for (const line of patch.split("\n")) {
    if (line.startsWith("+") && !line.startsWith("+++")) added += 1
    else if (line.startsWith("-") && !line.startsWith("---")) removed += 1
  }
  return { added, removed }
}

/** Keep a selected row visible inside a fixed-size list window. */
export function windowStart(selected: number, total: number, size: number): number {
  if (total <= size) return 0
  const half = Math.floor(size / 2)
  return Math.max(0, Math.min(Math.max(0, selected - half), total - size))
}

export function maskedSecret(value: string, max = 60): string {
  if (!value) return "(empty)"
  return `${"*".repeat(Math.min(value.length, max))}${value.length > max ? "…" : ""}`
}

const QUICK_NOTE_ROUTE_LIMIT = 8_000

/** A short single-line leading hash is a quick note; longer or multiline text is a prompt. */
export function isQuickNote(value: string): boolean {
  return value.startsWith("#") && !value.includes("\n") && value.length <= QUICK_NOTE_ROUTE_LIMIT
}

/** Copy text with the host clipboard utility; OSC52 remains the renderer's job. */
export function copyText(value: string): boolean {
  if (value.length === 0) return false
  const commands: Array<[string, string[]]> =
    process.platform === "win32"
      ? [["clip", []]]
      : process.platform === "darwin"
        ? [["pbcopy", []]]
        : [
            ["wl-copy", []],
            ["xclip", ["-selection", "clipboard"]],
            ["xsel", ["--clipboard", "--input"]],
          ]
  for (const [command, args] of commands) {
    try {
      execFileSync(command, args, {
        input: value,
        timeout: 2_000,
        stdio: ["pipe", "ignore", "ignore"],
      })
      return true
    } catch {
      // Try the next clipboard utility.
    }
  }
  return false
}

const HISTORY_LIMIT = 200

function projectKey(cwd: string): string {
  const resolved = resolve(cwd || process.cwd())
  return process.platform === "win32" ? resolved.toLowerCase() : resolved
}

export function sameProject(left: string, right: string): boolean {
  return projectKey(left) === projectKey(right)
}

function historyPath(home = process.env.SIWAH_HOME): string {
  return join(home ?? join(homedir(), ".siwah"), "prompt-history.json")
}

function readHistory(home?: string): Record<string, string[]> {
  try {
    const parsed = JSON.parse(readFileSync(historyPath(home), "utf8")) as unknown
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {}
    const result: Record<string, string[]> = {}
    for (const [key, value] of Object.entries(parsed)) {
      if (Array.isArray(value)) {
        result[key] = value.filter((item): item is string => typeof item === "string")
      }
    }
    return result
  } catch {
    return {}
  }
}

/** Prompt history is scoped to the project directory and survives restarts. */
export function loadPromptHistory(cwd: string, home?: string): string[] {
  return (readHistory(home)[projectKey(cwd)] ?? []).slice(-HISTORY_LIMIT)
}

export function savePromptHistory(cwd: string, entries: string[], home?: string): void {
  try {
    const store = readHistory(home)
    const key = projectKey(cwd)
    const next = entries.filter((entry) => entry.trim().length > 0).slice(-HISTORY_LIMIT)
    if (next.length > 0) store[key] = next
    else delete store[key]
    const path = historyPath(home)
    mkdirSync(dirname(path), { recursive: true })
    writeFileSync(path, `${JSON.stringify(store, null, 2)}\n`, { encoding: "utf8", mode: 0o600 })
    chmodSync(path, 0o600)
  } catch {
    // History is a convenience; a read-only home must not break the TUI.
  }
}

const nonChatModel =
  /(embedding|whisper|tts|dall-e|moderation|audio|realtime|transcribe|image|search|free)/i

export function pickChatModel(
  provider: string,
  models: { id: string; supports_tools?: boolean | null }[],
): string | null {
  const chat = models.filter((model) => !nonChatModel.test(model.id))
  const model = chat.find((item) => item.supports_tools !== false) ?? chat[0] ?? models[0]
  return model ? `${provider}/${model.id}` : null
}

export function relativeTime(iso: string): string {
  const then = Date.parse(iso)
  if (Number.isNaN(then)) return ""
  const seconds = Math.max(0, Math.round((Date.now() - then) / 1000))
  if (seconds < 60) return "just now"
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}
