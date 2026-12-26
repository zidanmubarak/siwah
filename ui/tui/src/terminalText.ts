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

export type TerminalStreamSanitizer = {
  push: (chunk: string) => string
}

/**
 * Stateful sanitizer for chunked terminal output. Escape sequences split across
 * chunks (CSI parameters, OSC payloads, and OSC ST terminators) are carried until
 * they complete instead of leaking their tail as text.
 */
export function createTerminalStreamSanitizer(): TerminalStreamSanitizer {
  let state: "normal" | "esc" | "csi" | "osc" | "oscEsc" = "normal"
  return {
    push(chunk: string): string {
      if (!chunk) return ""
      let output = ""
      for (let index = 0; index < chunk.length; index += 1) {
        const char = chunk[index] ?? ""
        const code = char.charCodeAt(0)
        if (state === "esc") {
          if (char === "[") {
            state = "csi"
            continue
          }
          if (char === "]") {
            state = "osc"
            continue
          }
          state = "normal"
          if (char === "\x1b") {
            state = "esc"
            continue
          }
          if (code < 0x20) {
            if (char === "\t" || char === "\n") output += char
            continue
          }
          if (code === 0x7f) continue
          output += char
          continue
        }
        if (state === "csi") {
          if (code >= 0x40 && code <= 0x7e) state = "normal"
          continue
        }
        if (state === "osc") {
          if (char === "\x07") state = "normal"
          else if (char === "\x1b") state = "oscEsc"
          continue
        }
        if (state === "oscEsc") {
          if (char === "\\") state = "normal"
          else if (char !== "\x1b") state = "osc"
          continue
        }
        if (char === "\x1b") {
          state = "esc"
          continue
        }
        if (code < 0x20) {
          if (char === "\t" || char === "\n") output += char
          continue
        }
        if (code === 0x7f) continue
        output += char
      }
      return output
    },
  }
}

/** Keep only the tail of a string so bounded live buffers stay small and current. */
export function boundTail(value: string, maxChars: number): string {
  if (!(maxChars > 0)) return ""
  if (!Number.isFinite(maxChars) || value.length <= maxChars) return value
  let tail = value.slice(value.length - Math.floor(maxChars))
  if (/^[\uDC00-\uDFFF]/.test(tail)) tail = tail.slice(1)
  return tail
}
