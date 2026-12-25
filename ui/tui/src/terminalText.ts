/**
 * Terminal escape/control stripping for untrusted tool output, summaries and
 * traces. Keeps tabs and newlines so text layout stays readable.
 */
const terminalEscapes =
  // biome-ignore lint/suspicious/noControlCharactersInRegex: This pattern removes terminal controls.
  /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]/g

/** Strip OSC/CSI escape sequences and C0 control characters (except tab/newline). */
export function sanitizeTerminalText(value: string): string {
  return typeof value === "string" ? value.replace(terminalEscapes, "") : ""
}

/** Keep only the tail of a string so bounded live buffers stay small and current. */
export function boundTail(value: string, maxChars: number): string {
  if (!(maxChars > 0)) return ""
  if (!Number.isFinite(maxChars) || value.length <= maxChars) return value
  let tail = value.slice(value.length - Math.floor(maxChars))
  if (/^[\uDC00-\uDFFF]/.test(tail)) tail = tail.slice(1)
  return tail
}
