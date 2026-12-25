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
