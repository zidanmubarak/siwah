import { sanitizeTerminalText } from "../terminalText"

/** Cap for live `tool.progress` buffering while a tool is still running. */
export const MAX_LIVE_PROGRESS_CHARS = 262_144

export type FormattedToolOutput = {
  kind: "json" | "text"
  language: string
  lines: string[]
  source: string
}

function jsonOutput(value: unknown): FormattedToolOutput | null {
  const source = JSON.stringify(value, null, 2)
  if (typeof source !== "string") return null
  return { kind: "json", language: "json", lines: source.split("\n"), source }
}

function parseJsonContainer(value: string): FormattedToolOutput | null {
  const trimmed = value.trim()
  const object = trimmed.startsWith("{") && trimmed.endsWith("}")
  const array = trimmed.startsWith("[") && trimmed.endsWith("]")
  if (!object && !array) return null
  try {
    const parsed: unknown = JSON.parse(trimmed)
    if (!parsed || typeof parsed !== "object") return null
    return jsonOutput(parsed)
  } catch {
    return null
  }
}

function textOutput(value: string): FormattedToolOutput {
  const source = value.replace(/\n+$/, "")
  return {
    kind: "text",
    language: "text",
    lines: source ? source.split("\n") : [],
    source,
  }
}

/**
 * Format tool output for a ToolCard: JSON objects/arrays (including notebook
 * JSON and escaped JSON strings) are pretty-printed, everything else is
 * sanitized plain text.
 */
export function formatToolOutput(raw: string): FormattedToolOutput {
  const sanitized = sanitizeTerminalText(typeof raw === "string" ? raw : "")
  let candidate = sanitized.trim()
  let unescaped: string | null = null
  for (let depth = 0; depth < 3; depth += 1) {
    const container = parseJsonContainer(candidate)
    if (container) return container
    if (!candidate.startsWith('"') || !candidate.endsWith('"')) break
    let parsed: unknown
    try {
      parsed = JSON.parse(candidate)
    } catch {
      break
    }
    if (typeof parsed !== "string") break
    unescaped = sanitizeTerminalText(parsed)
    candidate = unescaped.trim()
  }
  return textOutput(unescaped ?? sanitized)
}

const READ_FILE_LINE = /^ *(\d+)[ ]{2}(.*)$/

export type ReadFileLines = {
  lines: string[]
  start: number
  stripped: boolean
}

/**
 * `read_file` results arrive with backend line numbers ("    1  code").
 * Strip those prefixes so the TUI renders one gutter; keep the first line
 * number so offset reads continue numbering from the real file line.
 */
export function stripReadFileLineNumbers(lines: readonly string[]): ReadFileLines {
  if (lines.length === 0) return { lines: [], start: 1, stripped: false }
  const parsed: { number: number; text: string }[] = []
  for (const line of lines) {
    const match = READ_FILE_LINE.exec(line)
    if (!match) return { lines: [...lines], start: 1, stripped: false }
    parsed.push({ number: Number(match[1]), text: match[2] ?? "" })
  }
  const start = parsed[0]?.number ?? 1
  if (parsed.some((entry, index) => entry.number !== start + index)) {
    return { lines: [...lines], start: 1, stripped: false }
  }
  return { lines: parsed.map((entry) => entry.text), start, stripped: true }
}

export type DedupedToolOutput = {
  error: string
  output: string
}

/**
 * Failed tool results often carry the same message in `error` and `output`
 * (ToolResult.failure sets both). Keep a single copy so expanded tool views
 * do not print the failure twice.
 */
export function dedupeToolErrorOutput(error: string, output: string): DedupedToolOutput {
  const trimmedError = error.trim()
  const trimmedOutput = output.trim()
  if (!trimmedError || !trimmedOutput) return { error, output }
  if (trimmedError === trimmedOutput || trimmedOutput.includes(trimmedError)) {
    return { error: "", output }
  }
  if (trimmedError.includes(trimmedOutput)) return { error, output: "" }
  return { error, output }
}
