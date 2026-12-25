import type { MarkdownRow } from "./prism"

export type Align = "left" | "center" | "right"
export type ListKind = "bullet" | "ordered" | "task" | "quote" | "continuation"

export type LineBlock = {
  kind: "line"
  text: string
  code: boolean
  list?: ListKind
  depth?: number
}
export type HeadingBlock = { kind: "heading"; text: string; depth: number }
export type CodeBlock = { kind: "code"; lines: string[]; language: string; label?: string }
export type MermaidBlock = { kind: "mermaid"; lines: string[] }
export type TableBlock = { kind: "table"; header: string[]; rows: string[][]; align: Align[] }
export type MarkdownBlock = LineBlock | HeadingBlock | CodeBlock | MermaidBlock | TableBlock

type TableLine = {
  cells: string[]
  hadPipe: boolean
  leadingPipe: boolean
  trailingPipe: boolean
}

function parseTableLine(line: string): TableLine {
  const cells: string[] = []
  let current = ""
  let leadingPipe = false
  let lastDelimiterAt = -1
  let hadPipe = false
  let index = 0
  while (index < line.length) {
    const char = line[index] ?? ""
    if (char === "\\") {
      const next = line[index + 1]
      if (next === "|") {
        current += "|"
        index += 2
        continue
      }
      current += char
      index += 1
      continue
    }
    if (char === "`") {
      let run = 0
      while (line[index + run] === "`") run += 1
      let cursor = index + run
      let closing = -1
      while (cursor < line.length) {
        if (line[cursor] === "`") {
          let closeRun = 0
          while (line[cursor + closeRun] === "`") closeRun += 1
          if (closeRun === run) {
            closing = cursor
            break
          }
          cursor += closeRun
          continue
        }
        cursor += 1
      }
      if (closing >= 0) {
        current += line.slice(index, closing + run)
        index = closing + run
        continue
      }
      current += line.slice(index, index + run)
      index += run
      continue
    }
    if (char === "|") {
      hadPipe = true
      if (cells.length === 0 && current.trim() === "") leadingPipe = true
      cells.push(current.trim())
      current = ""
      lastDelimiterAt = index
      index += 1
      continue
    }
    current += char
    index += 1
  }
  cells.push(current.trim())
  const trailingPipe = lastDelimiterAt >= 0 && line.slice(lastDelimiterAt + 1).trim() === ""
  const result = cells
  if (hadPipe && leadingPipe) result.shift()
  if (hadPipe && trailingPipe) result.pop()
  return { cells: result, hadPipe, leadingPipe, trailingPipe }
}

export function tableCells(line: string): string[] {
  const parsed = parseTableLine(line)
  if (!parsed.hadPipe) return [line.trim()]
  return parsed.cells
}

export function isTableSeparator(line: string): boolean {
  const parsed = parseTableLine(line)
  if (!parsed.hadPipe) return false
  return parsed.cells.length > 0 && parsed.cells.every((cell) => /^:?-+:?$/.test(cell))
}

function hasTablePipe(line: string): boolean {
  return parseTableLine(line).hadPipe
}

function tableAlignments(separator: string, columns: number): Align[] {
  const cells = tableCells(separator)
  return Array.from({ length: columns }, (_, index) => {
    const cell = cells[index] ?? ""
    const left = cell.startsWith(":")
    const right = cell.endsWith(":")
    if (left && right) return "center"
    if (right) return "right"
    return "left"
  })
}

function indentWidth(value: string): number {
  let width = 0
  for (const char of value) width += char === "\t" ? 4 : 1
  return width
}

type ListInfo = { list: "bullet" | "ordered" | "task"; depth: number }

function parseList(text: string): ListInfo | null {
  const bullet = /^(\s*)([-*+])\s+(.*)$/.exec(text)
  if (bullet) {
    const depth = Math.min(4, Math.floor(indentWidth(bullet[1] ?? "") / 2))
    const task = /^\[( |x|X)\]\s+/.test(bullet[3] ?? "")
    return { list: task ? "task" : "bullet", depth }
  }
  const ordered = /^(\s*)(\d+)[.)]\s+(.*)$/.exec(text)
  if (ordered) {
    return {
      list: "ordered",
      depth: Math.min(4, Math.floor(indentWidth(ordered[1] ?? "") / 2)),
    }
  }
  return null
}

function parseQuote(text: string): { depth: number } | null {
  const quote = /^(\s*)((?:>\s?)+)(.*)$/.exec(text)
  if (!quote) return null
  return { depth: Math.max(1, (quote[2]?.match(/>/g) ?? []).length) }
}

export function markdownBlocks(rows: MarkdownRow[]): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = []
  let context: "none" | "list" | "quote" = "none"
  let index = 0
  while (index < rows.length) {
    const row = rows[index]
    if (!row) break
    if (row.code) {
      const lines: string[] = []
      let next = index
      while (next < rows.length && rows[next]?.code && rows[next]?.fenceId === row.fenceId) {
        const entry = rows[next]
        if (entry && !entry.emptyFence) lines.push(entry.text)
        next += 1
      }
      if (row.lang === "mermaid") {
        blocks.push({ kind: "mermaid", lines })
      } else {
        const block: CodeBlock = {
          kind: "code",
          lines,
          language: row.lang ?? "text",
        }
        if (row.label !== undefined) block.label = row.label
        blocks.push(block)
      }
      context = "none"
      index = next
      continue
    }

    const nextRow = rows[index + 1]
    if (hasTablePipe(row.text) && nextRow && !nextRow.code && isTableSeparator(nextRow.text)) {
      const header = tableCells(row.text)
      const align = tableAlignments(nextRow.text, header.length)
      const body: string[][] = []
      let next = index + 2
      while (next < rows.length) {
        const candidate = rows[next]
        if (
          !candidate ||
          candidate.code ||
          !hasTablePipe(candidate.text) ||
          candidate.text.trim().length === 0
        ) {
          break
        }
        body.push(tableCells(candidate.text))
        next += 1
      }
      blocks.push({ kind: "table", header, rows: body, align })
      context = "none"
      index = next
      continue
    }

    const list = parseList(row.text)
    const quote = parseQuote(row.text)
    const blank = row.text.trim().length === 0
    if (!blank && !list && !quote && nextRow && !nextRow.code && /^=+\s*$/.test(nextRow.text)) {
      blocks.push({ kind: "heading", text: row.text, depth: 1 })
      context = "none"
      index += 2
      continue
    }
    if (
      !blank &&
      !list &&
      !quote &&
      nextRow &&
      !nextRow.code &&
      /^-{2,}\s*$/.test(nextRow.text) &&
      !hasTablePipe(row.text)
    ) {
      blocks.push({ kind: "heading", text: row.text, depth: 2 })
      context = "none"
      index += 2
      continue
    }

    if (list) {
      blocks.push({
        kind: "line",
        text: row.text,
        code: false,
        list: list.list,
        depth: list.depth,
      })
      context = "list"
      index += 1
      continue
    }
    if (quote) {
      blocks.push({
        kind: "line",
        text: row.text,
        code: false,
        list: "quote",
        depth: quote.depth,
      })
      context = "quote"
      index += 1
      continue
    }
    if (blank) {
      blocks.push({ kind: "line", text: row.text, code: false })
      context = "none"
      index += 1
      continue
    }
    if (context !== "none" && /^[ \t]+/.test(row.text)) {
      const indent = /^[ \t]*/.exec(row.text)?.[0] ?? ""
      blocks.push({
        kind: "line",
        text: row.text,
        code: false,
        list: "continuation",
        depth: Math.max(1, Math.min(4, Math.floor(indentWidth(indent) / 2))),
      })
      index += 1
      continue
    }
    if (/^( {4}|\t)/.test(row.text)) {
      blocks.push({
        kind: "line",
        text: row.text.replace(/^( {4}|\t)/, ""),
        code: true,
      })
      context = "none"
      index += 1
      continue
    }
    blocks.push({ kind: "line", text: row.text, code: false })
    context = "none"
    index += 1
  }
  return blocks
}
