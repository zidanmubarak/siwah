/**
 * Small streaming markdown renderer.
 *
 * OpenTUI 0.8.3's MarkdownRenderable does not mount reliably when inserted by
 * Solid's dynamic Show/For paths. This renderer keeps the important markdown
 * affordances (headings, nested lists, task lists, quotes, fenced/indented
 * code, inline code, bold, italic, strikethrough, links, images, autolinks,
 * rules, and pipe tables) and remains differential because it is made of Text
 * renderables.
 */
import { TextAttributes } from "@opentui/core"
import { render as renderMermaid, sourceBox } from "lovely-mermaid"
import { createMemo, Index, Match, Show, Switch } from "solid-js"
import { CodeBlock as PrismCodeBlock } from "./CodeBlock"
import { useDimensions, useLayout, useStore, useTheme } from "./context"
import { parseInline, plainInline } from "./markdownInline"
import { markdownHref } from "./markdownLink"
import { tableNeedsStack, wrapMessageCells } from "./messageLayout"
import { classifyMarkdown, type MarkdownRow } from "./prism"

export type { InlineKind, InlineSegment } from "./markdownInline"
export { parseInline } from "./markdownInline"
export { classifyMarkdown } from "./prism"

type Align = "left" | "center" | "right"
type LineBlock = { kind: "line"; text: string; code: boolean }
type HeadingBlock = { kind: "heading"; text: string; depth: number }
type CodeBlock = { kind: "code"; lines: string[]; language: string }
type MermaidBlock = { kind: "mermaid"; lines: string[] }
type TableBlock = { kind: "table"; header: string[]; rows: string[][]; align: Align[] }
export type MarkdownBlock = LineBlock | HeadingBlock | CodeBlock | MermaidBlock | TableBlock

function tableCells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim())
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed.includes("|")) return false
  const cells = trimmed.replace(/^\|/, "").replace(/\|$/, "").split("|")
  return cells.length > 0 && cells.every((cell) => /^\s*:?-{1,}:?\s*$/.test(cell))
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

export function markdownBlocks(rows: MarkdownRow[]): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = []
  let index = 0
  while (index < rows.length) {
    const row = rows[index]
    if (row.code) {
      const lines: string[] = []
      let next = index
      while (next < rows.length && rows[next].code && rows[next].fenceId === row.fenceId) {
        lines.push(rows[next].text)
        next += 1
      }
      blocks.push(
        row.lang === "mermaid"
          ? { kind: "mermaid", lines }
          : { kind: "code", lines, language: row.lang ?? "text" },
      )
      index = next
      continue
    }
    if (
      row.text.includes("|") &&
      index + 1 < rows.length &&
      !rows[index + 1].code &&
      isTableSeparator(rows[index + 1].text)
    ) {
      const header = tableCells(row.text)
      const align = tableAlignments(rows[index + 1].text, header.length)
      const body: string[][] = []
      let next = index + 2
      while (
        next < rows.length &&
        !rows[next].code &&
        rows[next].text.includes("|") &&
        rows[next].text.trim().length > 0
      ) {
        body.push(tableCells(rows[next].text))
        next += 1
      }
      blocks.push({ kind: "table", header, rows: body, align })
      index = next
      continue
    }
    if (
      row.text.trim().length > 0 &&
      index + 1 < rows.length &&
      !rows[index + 1].code &&
      /^=+\s*$/.test(rows[index + 1].text)
    ) {
      blocks.push({ kind: "heading", text: row.text, depth: 1 })
      index += 2
      continue
    }
    if (
      row.text.trim().length > 0 &&
      index + 1 < rows.length &&
      !rows[index + 1].code &&
      /^-{2,}\s*$/.test(rows[index + 1].text) &&
      !row.text.includes("|")
    ) {
      blocks.push({ kind: "heading", text: row.text, depth: 2 })
      index += 2
      continue
    }
    blocks.push({ kind: "line", text: row.text, code: false })
    index += 1
  }
  return blocks
}

function plainCell(value: string): string {
  return plainInline(value)
}

function atxHeading(text: string): { depth: number; body: string } | null {
  const match = /^(#{1,6})[ \t]+(.*)$/.exec(text)
  if (!match) return null
  let body = (match[2] ?? "").replace(/[ \t]+$/, "")
  if (/^#+$/.test(body)) body = ""
  else body = body.replace(/[ \t]+#+$/, "")
  return { depth: (match[1] ?? "").length, body }
}

function useContentWidth() {
  const dimensions = useDimensions()
  return () => Math.max(2, dimensions().width - 10)
}

function wrapCell(value: string, width: number): string[] {
  return wrapMessageCells(plainCell(value), width)
}

function padLine(value: string, width: number, align: Align): string {
  const remaining = Math.max(0, width - Bun.stringWidth(value))
  const left = align === "right" ? remaining : align === "center" ? Math.floor(remaining / 2) : 0
  return `${" ".repeat(left)}${value}${" ".repeat(remaining - left)}`
}

function MarkdownTable(props: {
  header: string[]
  rows: string[][]
  align: Align[]
  width: number
}) {
  const theme = useTheme()
  const contentWidth = () => props.width
  const columns = createMemo(() =>
    props.rows.reduce(
      (count, row) => Math.max(count, row.length),
      Math.max(1, props.header.length),
    ),
  )
  const natural = () =>
    Array.from({ length: columns() }, (_, index) =>
      props.rows.reduce(
        (width, row) => Math.max(width, Bun.stringWidth(plainCell(row[index] ?? ""))),
        Math.max(3, Bun.stringWidth(plainCell(props.header[index] ?? ""))),
      ),
    )
  const widths = createMemo(() => {
    const count = columns()
    const budget = Math.max(count * 4, contentWidth() - 2 * Math.max(0, count - 1))
    const naturalWidths = natural()
    const minimum = naturalWidths.map((value, index) =>
      Math.min(
        value,
        Math.max(4, Math.min(14, Bun.stringWidth(plainCell(props.header[index] ?? "")))),
      ),
    )
    const result = naturalWidths.map((width) => Math.min(width, budget))
    let total = result.reduce((sum, value) => sum + value, 0)
    while (total > budget) {
      let index = -1
      let largest = 0
      for (let column = 0; column < result.length; column += 1) {
        const value = result[column] ?? 0
        if (value > (minimum[column] ?? 4) && value > largest) {
          largest = value
          index = column
        }
      }
      if (index < 0) break
      result[index] = (result[index] ?? 0) - 1
      total -= 1
    }
    while (total > budget) {
      let index = -1
      let largest = 0
      for (let column = 0; column < result.length; column += 1) {
        const value = result[column] ?? 0
        if (value > 3 && value > largest) {
          largest = value
          index = column
        }
      }
      if (index < 0) break
      result[index] = (result[index] ?? 0) - 1
      total -= 1
    }
    return result
  })
  const tableWidth = () =>
    widths().reduce((sum, width) => sum + width, 0) + 2 * Math.max(0, columns() - 1)
  const rowLines = (cells: string[], tone: "header" | "body") => {
    const wrapped = Array.from({ length: columns() }, (_, index) =>
      wrapCell(cells[index] ?? "", widths()[index] ?? 4),
    )
    const height = Math.max(1, ...wrapped.map((lines) => lines.length))
    const result: { text: string; tone: "header" | "body" | "rule" }[] = []
    for (let line = 0; line < height; line += 1) {
      const text = wrapped
        .map((lines, index) =>
          padLine(lines[line] ?? "", widths()[index] ?? 4, props.align[index] ?? "left"),
        )
        .join("  ")
      result.push({ text, tone })
    }
    return result
  }
  const lines = createMemo(() => {
    if (tableNeedsStack(columns(), contentWidth())) {
      const stacked: { text: string; tone: "header" | "body" | "rule" }[] = []
      for (const [index, cells] of props.rows.entries()) {
        if (index) stacked.push({ text: " ", tone: "rule" })
        for (let column = 0; column < columns(); column += 1) {
          const label = props.header[column] || `Column ${column + 1}`
          for (const text of wrapCell(label, contentWidth())) stacked.push({ text, tone: "header" })
          for (const text of wrapCell(cells[column] ?? "", contentWidth()))
            stacked.push({ text, tone: "body" })
        }
      }
      if (!props.rows.length) {
        for (const label of props.header) {
          for (const text of wrapCell(label, contentWidth())) stacked.push({ text, tone: "header" })
        }
      }
      return stacked
    }
    const result: { text: string; tone: "header" | "body" | "rule" }[] = [
      { text: " ", tone: "rule" },
      ...rowLines(props.header, "header"),
      { text: "─".repeat(tableWidth()), tone: "rule" },
    ]
    for (const cells of props.rows) result.push(...rowLines(cells, "body"))
    result.push({ text: " ", tone: "rule" })
    return result
  })
  return (
    <Index each={lines()}>
      {(line) => (
        <text
          fg={
            line().tone === "rule"
              ? theme.border
              : line().tone === "header"
                ? theme.accent
                : theme.text
          }
          width="100%"
          minWidth={0}
          flexShrink={0}
          wrapMode="char"
        >
          {line().text}
        </text>
      )}
    </Index>
  )
}

function MermaidBlockView(props: { lines: string[]; width: number }) {
  const theme = useTheme()
  const layout = useLayout()
  const source = () => props.lines.join("\n")
  const art = createMemo(() => {
    try {
      return renderMermaid(source())
    } catch {
      return null
    }
  })
  const fallback = createMemo(() => sourceBox(source(), Math.max(20, props.width)))
  const visible = createMemo(() => {
    const value = art()
    return value && value.width <= props.width ? value.plain : fallback().plain
  })
  return (
    <box
      flexDirection="column"
      width="100%"
      backgroundColor={theme.panel}
      {...(layout === "next" ? {} : { border: ["left"] as const, borderColor: theme.accentAlt })}
      paddingLeft={1}
    >
      <text fg={theme.accent} wrapMode="none">
        mermaid
      </text>
      <Index each={visible()}>
        {(line) => (
          <text fg={theme.muted} wrapMode="none">
            {line() || " "}
          </text>
        )}
      </Index>
    </box>
  )
}

function HeadingView(props: { text: string }) {
  const theme = useTheme()
  const store = useStore()
  return (
    <text fg={theme.markdownHeading} attributes={TextAttributes.BOLD} wrapMode="word">
      {inline(props.text, theme, store.session()?.cwd ?? store.workspacePath())}
    </text>
  )
}

function LineView(props: { text: string; code: boolean; width: number }) {
  const theme = useTheme()
  const store = useStore()
  // Parse data, not JSX: appending to a paragraph must update the same Text
  // renderable, preserving selection and the viewport's layout anchor.
  const line = createMemo(() => {
    const normal = { body: props.text, prefix: "", tone: "text", bold: false, depth: 0 }
    if (props.code) return { ...normal, tone: "code" }
    const heading = atxHeading(props.text)
    if (heading)
      return { ...normal, body: heading.body, tone: "heading", bold: true, depth: heading.depth }
    const bullet = /^(\s*)([-*+])\s+(.*)$/.exec(props.text)
    if (bullet) {
      const depth = Math.min(4, Math.floor((bullet[1]?.length ?? 0) / 2))
      const indent = "  ".repeat(depth)
      const marker = depth === 0 ? "•" : depth === 1 ? "◦" : "▪"
      const task = /^\[( |x|X)\]\s+(.*)$/.exec(bullet[3] ?? "")
      return {
        ...normal,
        prefix: `${indent}${task ? ((task[1] ?? "").toLowerCase() === "x" ? "☑" : "☐") : marker} `,
        body: task ? (task[2] ?? "") : (bullet[3] ?? ""),
      }
    }
    const ordered = /^(\s*)(\d+)[.)]\s+(.*)$/.exec(props.text)
    if (ordered) {
      const depth = Math.min(4, Math.floor((ordered[1]?.length ?? 0) / 2))
      return { ...normal, prefix: `${"  ".repeat(depth)}${ordered[2]}. `, body: ordered[3] ?? "" }
    }
    const quote = /^(\s*)((?:>\s?)+)(.*)$/.exec(props.text)
    if (quote) {
      const depth = (quote[2]?.match(/>/g) ?? []).length
      return { ...normal, prefix: "│ ".repeat(depth), body: quote[3] ?? "", tone: "quote" }
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(props.text.trim())) {
      return { ...normal, body: "─".repeat(props.width), tone: "rule" }
    }
    if (/^( {4}|\t)/.test(props.text)) {
      return { ...normal, body: props.text.replace(/^( {4}|\t)/, ""), tone: "code" }
    }
    return normal
  })
  const color = () => {
    if (line().tone === "heading") return theme.markdownHeading
    if (line().tone === "code") return theme.user
    if (line().tone === "quote") return theme.markdownQuote
    if (line().tone === "rule") return theme.border
    return theme.assistant
  }
  return (
    <text
      fg={color()}
      bg={line().tone === "code" ? theme.panel : undefined}
      attributes={line().bold ? TextAttributes.BOLD : 0}
      width="100%"
      minWidth={0}
      flexGrow={0}
      flexShrink={0}
      wrapMode="word"
    >
      <span style={{ fg: line().tone === "quote" ? theme.dim : theme.accent }}>
        {line().prefix}
      </span>
      {line().tone === "code"
        ? line().body || " "
        : inline(line().body || " ", theme, store.session()?.cwd ?? store.workspacePath())}
    </text>
  )
}

function BlockView(props: { block: MarkdownBlock; width: number }) {
  const table = () => props.block as TableBlock
  const code = () => props.block as CodeBlock
  const mermaid = () => props.block as MermaidBlock
  const heading = () => props.block as HeadingBlock
  const line = () => props.block as LineBlock
  return (
    <Switch>
      <Match when={props.block.kind === "table"}>
        <MarkdownTable
          header={table().header}
          rows={table().rows}
          align={table().align}
          width={props.width}
        />
      </Match>
      <Match when={props.block.kind === "code"}>
        <PrismCodeBlock lines={code().lines} language={code().language} width={props.width} />
      </Match>
      <Match when={props.block.kind === "mermaid"}>
        <MermaidBlockView lines={mermaid()?.lines ?? []} width={props.width} />
      </Match>
      <Match when={props.block.kind === "heading"}>
        <HeadingView text={heading().text} />
      </Match>
      <Match when={props.block.kind === "line"}>
        <LineView text={line().text} code={line().code} width={props.width} />
      </Match>
    </Switch>
  )
}

export function MarkdownText(props: { content: string; streaming: boolean }) {
  const rows = createMemo(() => classifyMarkdown(props.content))
  const blocks = createMemo(() => {
    const compact: MarkdownBlock[] = []
    let previousBlank = false
    for (const block of markdownBlocks(rows())) {
      const blank = block.kind === "line" && !block.code && block.text.trim() === ""
      if (blank && previousBlank) continue
      compact.push(block)
      previousBlank = blank
    }
    return compact
  })
  const contentWidth = useContentWidth()

  return (
    <Show when={props.content.length > 0 || props.streaming}>
      <box flexDirection="column" width="100%" minWidth={0} flexGrow={0} flexShrink={0}>
        <Index each={blocks()}>
          {(block) => <BlockView block={block()} width={contentWidth()} />}
        </Index>
      </box>
    </Show>
  )
}

function inline(value: string | null | undefined, theme: ReturnType<typeof useTheme>, cwd: string) {
  return parseInline(value ?? "").map((segment) => {
    if (segment.kind === "image") {
      return <span style={{ fg: theme.accentAlt }}>{`▧ ${segment.text || "image"}`}</span>
    }
    const isCode = segment.kind === "code"
    const isLink = segment.href !== undefined
    const isStrike = segment.kind === "strike" || segment.strike === true
    const isBold = segment.kind === "bold" || segment.kind === "bolditalic" || segment.bold === true
    const isItalic =
      segment.kind === "italic" || segment.kind === "bolditalic" || segment.italic === true
    const style: {
      fg?: string
      bold?: boolean
      italic?: boolean
      underline?: boolean
      strikethrough?: boolean
    } = {}
    if (isCode) style.fg = theme.markdownCode
    else if (isLink) style.fg = theme.markdownLink
    else if (isStrike) style.fg = theme.markdownQuote
    if (isLink) style.underline = true
    if (isStrike) style.strikethrough = true
    if (isBold) style.bold = true
    if (isItalic) style.italic = true
    if (isLink) {
      const href = markdownHref(segment.href ?? "", cwd)
      if (href)
        return (
          <a href={href} style={style}>
            {segment.text}
          </a>
        )
      return <span style={{ ...style, fg: theme.muted, underline: false }}>{segment.text}</span>
    }
    return <span style={style}>{segment.text}</span>
  })
}
