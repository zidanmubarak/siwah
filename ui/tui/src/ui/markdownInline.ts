export type InlineKind =
  | "text"
  | "code"
  | "bold"
  | "italic"
  | "bolditalic"
  | "strike"
  | "link"
  | "image"

export type InlineSegment = {
  text: string
  kind: InlineKind
  href?: string
  bold?: boolean
  italic?: boolean
  strike?: boolean
}

type StyleContext = {
  bold: boolean
  italic: boolean
  strike: boolean
  href?: string
}

type LinkMatch = {
  image: boolean
  label: string
  destination: string
  end: number
}

const asciiPunctuation = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"

function isWhitespace(char: string | undefined): boolean {
  return char === undefined || /\s/u.test(char)
}

function isPunctuation(char: string | undefined): boolean {
  return char !== undefined && /[\p{P}\p{S}]/u.test(char)
}

function flanking(before: string | undefined, after: string | undefined) {
  const left =
    !isWhitespace(after) && (!isPunctuation(after) || isWhitespace(before) || isPunctuation(before))
  const right =
    !isWhitespace(before) && (!isPunctuation(before) || isWhitespace(after) || isPunctuation(after))
  return { left, right }
}

function delimiterCanOpen(marker: string, before: string | undefined, after: string | undefined) {
  const { left, right } = flanking(before, after)
  if (marker === "_") return left && (!right || isPunctuation(before))
  return left
}

function delimiterCanClose(marker: string, before: string | undefined, after: string | undefined) {
  const { left, right } = flanking(before, after)
  if (marker === "_") return right && (!left || isPunctuation(after))
  return right
}

function countRun(value: string, start: number, end: number, char: string): number {
  let cursor = start
  while (cursor < end && value[cursor] === char) cursor += 1
  return cursor - start
}

function delimiterWidth(marker: string, run: number): number {
  if (marker === "~") return run === 2 ? 2 : 0
  if (run === 1) return 1
  if (run === 2) return 2
  if (run === 3) return 3
  return 0
}

function unescapeValue(value: string): string {
  let result = ""
  for (let index = 0; index < value.length; index += 1) {
    const char = value[index] ?? ""
    const next = value[index + 1]
    if (char === "\\" && next !== undefined && asciiPunctuation.includes(next)) {
      result += next
      index += 1
      continue
    }
    result += char
  }
  return result
}

function parseCodeSpan(
  value: string,
  index: number,
  end: number,
): { text: string; end: number } | null {
  const run = countRun(value, index, end, "`")
  let cursor = index + run
  while (cursor < end) {
    if (value[cursor] === "`") {
      const close = countRun(value, cursor, end, "`")
      if (close === run) {
        let content = value.slice(index + run, cursor).replace(/\n/g, " ")
        if (
          content.length >= 2 &&
          content.startsWith(" ") &&
          content.endsWith(" ") &&
          content.trim().length > 0
        ) {
          content = content.slice(1, -1)
        }
        return { text: content, end: cursor + close }
      }
      cursor += close
      continue
    }
    cursor += 1
  }
  return null
}

function extractDestination(raw: string): string {
  if (!raw) return ""
  if (raw.startsWith("<")) {
    let cursor = 1
    while (cursor < raw.length) {
      const char = raw[cursor] ?? ""
      if (char === "\\") {
        cursor += 2
        continue
      }
      if (char === ">") return unescapeValue(raw.slice(1, cursor)).trim()
      cursor += 1
    }
    return ""
  }
  let depth = 0
  let cursor = 0
  while (cursor < raw.length) {
    const char = raw[cursor] ?? ""
    if (char === "\\") {
      cursor += 2
      continue
    }
    if (char === "(") {
      depth += 1
      cursor += 1
      continue
    }
    if (char === ")") {
      if (depth > 0) depth -= 1
      cursor += 1
      continue
    }
    if (/\s/u.test(char) && depth === 0) break
    cursor += 1
  }
  return unescapeValue(raw.slice(0, cursor)).trim()
}

function parseDestination(
  value: string,
  open: number,
  end: number,
): { destination: string; end: number } | null {
  if (value[open] !== "(") return null
  let depth = 1
  let cursor = open + 1
  while (cursor < end) {
    const char = value[cursor] ?? ""
    if (char === "\\") {
      cursor += 2
      continue
    }
    if (char === "(") {
      depth += 1
      cursor += 1
      continue
    }
    if (char === ")") {
      depth -= 1
      if (depth === 0) break
      cursor += 1
      continue
    }
    cursor += 1
  }
  if (depth !== 0 || cursor >= end) return null
  const destination = extractDestination(value.slice(open + 1, cursor).trim())
  if (!destination) return null
  return { destination, end: cursor + 1 }
}

function tryLink(value: string, index: number, end: number): LinkMatch | null {
  const image = value[index] === "!" && value[index + 1] === "["
  if (!image && value[index] !== "[") return null
  const start = image ? index + 2 : index + 1
  let depth = 0
  let cursor = start
  while (cursor < end) {
    const char = value[cursor] ?? ""
    if (char === "\\") {
      cursor += 2
      continue
    }
    if (char === "`") {
      const code = parseCodeSpan(value, cursor, end)
      if (code) {
        cursor = code.end
        continue
      }
      cursor += countRun(value, cursor, end, "`")
      continue
    }
    if (char === "[") {
      depth += 1
      cursor += 1
      continue
    }
    if (char === "]") {
      if (depth === 0) break
      depth -= 1
      cursor += 1
      continue
    }
    cursor += 1
  }
  if (cursor >= end || value[cursor] !== "]") return null
  const labelEnd = cursor
  if (labelEnd === start && !image) return null
  const destination = parseDestination(value, labelEnd + 1, end)
  if (!destination) return null
  return {
    image,
    label: value.slice(start, labelEnd),
    destination: destination.destination,
    end: destination.end,
  }
}

function parseAutolink(
  value: string,
  index: number,
): { text: string; href: string; end: number } | null {
  if (value[index] !== "<") return null
  const close = value.indexOf(">", index + 1)
  if (close < 0) return null
  const content = value.slice(index + 1, close)
  if (/\s/u.test(content) || !/^https?:\/\/[^\s<>]+$/i.test(content)) return null
  return { text: content, href: content, end: close + 1 }
}

function countChar(value: string, char: string): number {
  let count = 0
  for (const entry of value) if (entry === char) count += 1
  return count
}

function trimBareUrl(raw: string): string {
  let end = raw.length
  const trailing = "?!.,:;*_~'\""
  while (end > 0) {
    const char = raw[end - 1] ?? ""
    if (trailing.includes(char)) {
      end -= 1
      continue
    }
    if (char === ")" && countChar(raw.slice(0, end), ")") > countChar(raw.slice(0, end), "(")) {
      end -= 1
      continue
    }
    if (char === "]" && countChar(raw.slice(0, end), "]") > countChar(raw.slice(0, end), "[")) {
      end -= 1
      continue
    }
    if (char === "}" && countChar(raw.slice(0, end), "}") > countChar(raw.slice(0, end), "{")) {
      end -= 1
      continue
    }
    break
  }
  return raw.slice(0, end)
}

function parseBareUrl(
  value: string,
  index: number,
): { text: string; href: string; end: number } | null {
  if (index > 0 && /[A-Za-z0-9_]/u.test(value[index - 1] ?? "")) return null
  const scheme = /^https?:\/\//i.exec(value.slice(index))
  if (!scheme) return null
  let cursor = index
  while (cursor < value.length) {
    const char = value[cursor] ?? ""
    if (/\s/u.test(char) || char === "<" || char === ">" || char === "`") break
    cursor += 1
  }
  const raw = value.slice(index, cursor)
  const trimmed = trimBareUrl(raw)
  if (trimmed.length <= scheme[0].length) return null
  return { text: trimmed, href: trimmed, end: index + trimmed.length }
}

function textSegment(text: string, context: StyleContext): InlineSegment {
  let kind: InlineKind
  if (context.bold && context.italic) kind = "bolditalic"
  else if (context.bold) kind = "bold"
  else if (context.italic) kind = "italic"
  else if (context.strike) kind = "strike"
  else if (context.href !== undefined) kind = "link"
  else kind = "text"
  const segment: InlineSegment = { text, kind }
  if (context.href !== undefined) segment.href = context.href
  if (context.strike && kind !== "strike") segment.strike = true
  return segment
}

function codeSegment(text: string, context: StyleContext): InlineSegment {
  const segment: InlineSegment = { text, kind: "code" }
  if (context.href !== undefined) segment.href = context.href
  if (context.bold) segment.bold = true
  if (context.italic) segment.italic = true
  if (context.strike) segment.strike = true
  return segment
}

function applyStyle(context: StyleContext, marker: string, width: number): StyleContext {
  if (marker === "~") return { ...context, strike: true }
  if (width === 1) return { ...context, italic: true }
  if (width === 2) return { ...context, bold: true }
  return { ...context, bold: true, italic: true }
}

function isIdentifierContent(value: string): boolean {
  return value.length > 0 && /^[A-Za-z0-9_]+$/.test(value) && /[A-Za-z0-9]/.test(value)
}

type ClosingMatch = { closeStart: number; afterClose: number }

type DelimiterToken = {
  start: number
  run: number
  width: number
  canOpen: boolean
  canClose: boolean
  index: number
  match?: DelimiterToken
  leftover?: number
}

type MarkerTable = {
  byStart: Map<number, DelimiterToken>
  tokens: DelimiterToken[]
  memo: Map<number, DelimiterToken | null>
}

type DelimiterMatcher = {
  closeAt: (marker: string, start: number, width: number) => ClosingMatch | null
}

function buildDelimiterMatcher(value: string): DelimiterMatcher {
  const tables = new Map<string, MarkerTable>()
  for (const marker of ["*", "_", "~"]) {
    tables.set(marker, { byStart: new Map(), tokens: [], memo: new Map() })
  }
  const end = value.length
  let cursor = 0
  while (cursor < end) {
    const char = value[cursor] ?? ""
    if (char === "\\") {
      cursor += 2
      continue
    }
    if (char === "`") {
      const code = parseCodeSpan(value, cursor, end)
      if (code) {
        cursor = code.end
        continue
      }
      cursor += countRun(value, cursor, end, "`")
      continue
    }
    if (char === "!" || char === "[") {
      const link = tryLink(value, cursor, end)
      if (link) {
        cursor = link.end
        continue
      }
    }
    if (char === "<") {
      const autolink = parseAutolink(value, cursor)
      if (autolink) {
        cursor = autolink.end
        continue
      }
    }
    const table = tables.get(char)
    if (table) {
      const run = countRun(value, cursor, end, char)
      const before = value[cursor - 1]
      const after = value[cursor + run]
      const token: DelimiterToken = {
        start: cursor,
        run,
        width: delimiterWidth(char, run),
        canOpen: delimiterCanOpen(char, before, after),
        canClose: delimiterCanClose(char, before, after),
        index: table.tokens.length,
      }
      table.tokens.push(token)
      table.byStart.set(cursor, token)
      cursor += run
      continue
    }
    cursor += 1
  }

  // Match open-only delimiter runs once in a single left-to-right pass. Inside
  // any closing scan, runs that can close are closers only; open-only runs are
  // pushed below. A closer's leftover capacity after popping an opener is saved
  // so nested scans can skip a whole matched pair in O(1).
  for (const table of tables.values()) {
    const stack: DelimiterToken[] = []
    for (const token of table.tokens) {
      if (token.canClose) {
        let available = token.run
        while (stack.length > 0) {
          const top = stack[stack.length - 1]
          if (!top || available < top.width) break
          stack.pop()
          available -= top.width
          top.match = token
          top.leftover = available
        }
      } else if (token.canOpen && token.width > 0) {
        stack.push(token)
      }
    }
  }

  const effective = (table: MarkerTable, start: number, width: number): DelimiterToken | null => {
    const key = (index: number) => index * 4 + width
    const path: number[] = []
    let index = start
    let result: DelimiterToken | null = null
    while (true) {
      if (index >= table.tokens.length) {
        result = null
        break
      }
      const memoKey = key(index)
      const cached = table.memo.get(memoKey)
      if (cached !== undefined) {
        result = cached
        break
      }
      path.push(memoKey)
      const token = table.tokens[index]
      if (!token) {
        result = null
        break
      }
      if (token.canClose) {
        if (token.run >= width) {
          result = token
          break
        }
        index += 1
        continue
      }
      if (token.canOpen && token.width > 0) {
        const match = token.match
        if (!match) {
          result = null
          break
        }
        if ((token.leftover ?? 0) >= width) {
          result = match
          break
        }
        index = match.index + 1
        continue
      }
      index += 1
    }
    for (const memoKey of path) table.memo.set(memoKey, result)
    return result
  }

  return {
    closeAt(marker, start, width) {
      const table = tables.get(marker)
      if (!table) return null
      const opener = table.byStart.get(start)
      if (!opener?.canOpen || opener.width === 0) return null
      const closing = effective(table, opener.index + 1, width)
      if (!closing) return null
      return {
        closeStart: closing.start + closing.run - width,
        afterClose: closing.start + closing.run,
      }
    },
  }
}

function parseRange(value: string, context: StyleContext): InlineSegment[] {
  const segments: InlineSegment[] = []
  let text = ""
  let matcher: DelimiterMatcher | null = null
  const flush = () => {
    if (!text) return
    segments.push(textSegment(text, context))
    text = ""
  }
  let index = 0
  while (index < value.length) {
    const char = value[index] ?? ""
    if (char === "\\") {
      const next = value[index + 1]
      if (next !== undefined && asciiPunctuation.includes(next)) {
        text += next
        index += 2
        continue
      }
      text += char
      index += 1
      continue
    }
    if (char === "`") {
      const code = parseCodeSpan(value, index, value.length)
      if (code) {
        flush()
        segments.push(codeSegment(code.text, context))
        index = code.end
        continue
      }
      const run = countRun(value, index, value.length, "`")
      text += value.slice(index, index + run)
      index += run
      continue
    }
    if (char === "!" || char === "[") {
      const link = tryLink(value, index, value.length)
      if (link) {
        flush()
        if (link.image) {
          segments.push({
            text: plainInline(link.label),
            kind: "image",
            href: link.destination,
          })
        } else {
          segments.push(...parseRange(link.label, { ...context, href: link.destination }))
        }
        index = link.end
        continue
      }
      if (char === "!" && value[index + 1] === "[") {
        text += "!"
        index += 1
        continue
      }
      if (char === "[") {
        text += "["
        index += 1
        continue
      }
      text += char
      index += 1
      continue
    }
    if (char === "<") {
      const autolink = parseAutolink(value, index)
      if (autolink) {
        if (context.href !== undefined) {
          text += value.slice(index, autolink.end)
          index = autolink.end
          continue
        }
        flush()
        segments.push(textSegment(autolink.text, { ...context, href: autolink.href }))
        index = autolink.end
        continue
      }
      text += char
      index += 1
      continue
    }
    if ((char === "h" || char === "H") && context.href === undefined) {
      const url = parseBareUrl(value, index)
      if (url) {
        flush()
        segments.push(textSegment(url.text, { ...context, href: url.href }))
        index = url.end
        continue
      }
    }
    if (char === "*" || char === "_" || char === "~") {
      const run = countRun(value, index, value.length, char)
      const width = delimiterWidth(char, run)
      if (width > 0) {
        const before = value[index - 1]
        const after = value[index + run]
        if (delimiterCanOpen(char, before, after)) {
          if (!matcher) matcher = buildDelimiterMatcher(value)
          const closing = matcher.closeAt(char, index, width)
          if (closing) {
            const content = value.slice(index + width, closing.closeStart)
            const identifierDunder = char === "_" && width === 2 && isIdentifierContent(content)
            if (!identifierDunder) {
              flush()
              const inner = parseRange(content, applyStyle(context, char, width))
              segments.push(...inner)
              index = closing.afterClose
              continue
            }
          }
        }
      }
      text += value.slice(index, index + run)
      index += run
      continue
    }
    text += char
    index += 1
  }
  flush()
  return segments
}

export function parseInline(value: string | null | undefined): InlineSegment[] {
  if (!value) return []
  return parseRange(value, { bold: false, italic: false, strike: false })
}

export function plainInline(value: string): string {
  return parseInline(value)
    .map((segment) => segment.text)
    .join("")
}
