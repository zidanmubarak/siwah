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
import type { BoxRenderable } from "@opentui/core"
import { TextAttributes } from "@opentui/core"
import {
  type MermaidArt,
  type Role,
  render as renderMermaid,
  type Span,
  sourceBox,
} from "lovely-mermaid"
import {
  createEffect,
  createMemo,
  createSignal,
  Index,
  Match,
  onCleanup,
  Show,
  Switch,
} from "solid-js"
import { clipCells } from "../util"
import { CodeBlock as PrismCodeBlock } from "./CodeBlock"
import { useDimensions, useLayout, useStore, useTheme } from "./context"
import {
  type Align,
  type CodeBlock,
  type HeadingBlock,
  type LineBlock,
  type MarkdownBlock,
  type MermaidBlock,
  markdownBlocks,
  type TableBlock,
} from "./markdownBlocks"
import { type InlineSegment, parseInline, plainInline } from "./markdownInline"
import { markdownHref } from "./markdownLink"
import { tableNeedsStack } from "./messageLayout"
import { classifyMarkdown } from "./prism"

export { markdownBlocks, tableCells } from "./markdownBlocks"
export type { InlineKind, InlineSegment } from "./markdownInline"
export { parseInline } from "./markdownInline"
export { classifyMarkdown } from "./prism"

function atxHeading(text: string): { depth: number; body: string } | null {
  const match = /^(#{1,6})[ \t]+(.*)$/.exec(text)
  if (!match) return null
  let body = (match[2] ?? "").replace(/[ \t]+$/, "")
  if (/^#+$/.test(body)) body = ""
  else body = body.replace(/[ \t]+#+$/, "")
  return { depth: (match[1] ?? "").length, body }
}

function headingAttributes(depth: number): number {
  switch (Math.min(6, Math.max(1, depth))) {
    case 1:
      return TextAttributes.BOLD | TextAttributes.UNDERLINE
    case 2:
      return TextAttributes.BOLD
    case 3:
      return TextAttributes.BOLD | TextAttributes.ITALIC
    case 4:
      return TextAttributes.ITALIC
    case 5:
      return TextAttributes.UNDERLINE
    default:
      return TextAttributes.DIM
  }
}

type StyledGlyph = { text: string; segment: InlineSegment }

const graphemes = new Intl.Segmenter(undefined, { granularity: "grapheme" })

function glyphsFor(value: string): StyledGlyph[] {
  const glyphs: StyledGlyph[] = []
  for (const segment of parseInline(value)) {
    for (const part of graphemes.segment(segment.text)) {
      glyphs.push({ text: part.segment, segment })
    }
  }
  return glyphs
}

function sameInlineStyle(first: InlineSegment, second: InlineSegment): boolean {
  return (
    first.kind === second.kind &&
    first.href === second.href &&
    first.bold === second.bold &&
    first.italic === second.italic &&
    first.strike === second.strike
  )
}

function segmentsForGlyphs(glyphs: StyledGlyph[]): InlineSegment[] {
  const segments: InlineSegment[] = []
  for (const glyph of glyphs) {
    const last = segments[segments.length - 1]
    if (last && sameInlineStyle(last, glyph.segment)) {
      last.text += glyph.text
      continue
    }
    segments.push({ ...glyph.segment, text: glyph.text })
  }
  return segments
}

function segmentsWidth(segments: InlineSegment[]): number {
  return segments.reduce((sum, segment) => sum + Bun.stringWidth(segment.text), 0)
}

/** Wrap cell contents by display cells while keeping inline styles attached. */
function wrapStyledCell(value: string, width: number): InlineSegment[][] {
  const limit = Math.max(2, Math.floor(width))
  const glyphs = glyphsFor(value)
  const words: StyledGlyph[][] = []
  let word: StyledGlyph[] = []
  for (const glyph of glyphs) {
    if (/^\s+$/u.test(glyph.text)) {
      if (word.length > 0) {
        words.push(word)
        word = []
      }
      continue
    }
    word.push(glyph)
  }
  if (word.length > 0) words.push(word)
  if (words.length === 0) return [[{ text: "", kind: "text" }]]

  const lines: StyledGlyph[][] = []
  let current: StyledGlyph[] = []
  let used = 0
  const flush = () => {
    if (current.length > 0) lines.push(current)
    current = []
    used = 0
  }
  for (const entry of words) {
    const entryWidth = entry.reduce((sum, glyph) => sum + Bun.stringWidth(glyph.text), 0)
    if (current.length > 0 && used + 1 + entryWidth > limit) flush()
    if (entryWidth <= limit) {
      if (current.length > 0) {
        current.push({ text: " ", segment: { text: " ", kind: "text" } })
        used += 1
      }
      for (const glyph of entry) {
        current.push(glyph)
        used += Bun.stringWidth(glyph.text)
      }
      continue
    }
    for (const glyph of entry) {
      const size = Bun.stringWidth(glyph.text)
      if (current.length > 0 && used + size > limit) flush()
      current.push(glyph)
      used += size
    }
  }
  flush()
  if (lines.length === 0) return [[{ text: "", kind: "text" }]]
  return lines.map(segmentsForGlyphs)
}

function padSegments(segments: InlineSegment[], width: number, align: Align): InlineSegment[] {
  const remaining = Math.max(0, width - segmentsWidth(segments))
  const left = align === "right" ? remaining : align === "center" ? Math.floor(remaining / 2) : 0
  const result: InlineSegment[] = []
  if (left > 0) result.push({ text: " ".repeat(left), kind: "text" })
  result.push(...segments)
  if (remaining - left > 0) result.push({ text: " ".repeat(remaining - left), kind: "text" })
  return result
}

type RenderedTableLine = {
  tone: "header" | "body" | "rule"
  text?: string
  segments?: InlineSegment[]
}

function MarkdownTable(props: {
  header: string[]
  rows: string[][]
  align: Align[]
  width: number
}) {
  const theme = useTheme()
  const store = useStore()
  const contentWidth = () => Math.max(2, Math.floor(props.width))
  const columns = createMemo(() =>
    props.rows.reduce(
      (count, row) => Math.max(count, row.length),
      Math.max(1, props.header.length),
    ),
  )
  const widths = createMemo(() => {
    const count = Math.max(1, columns())
    const gap = 2 * Math.max(0, count - 1)
    const budget = Math.max(1, contentWidth() - gap)
    const natural = Array.from({ length: count }, (_, column) => {
      let widest = Math.max(3, Bun.stringWidth(plainInline(props.header[column] ?? "")))
      for (const row of props.rows) {
        widest = Math.max(widest, Bun.stringWidth(plainInline(row[column] ?? "")))
      }
      return widest
    })
    const minimum = natural.map((value, column) =>
      Math.min(
        value,
        Math.max(3, Math.min(14, Bun.stringWidth(plainInline(props.header[column] ?? "")))),
      ),
    )
    const result = natural.map((value) => Math.min(value, budget))
    let total = result.reduce((sum, value) => sum + value, 0)
    const shrink = (floorOf: (column: number) => number) => {
      while (total > budget) {
        let target = -1
        let largest = 0
        for (let column = 0; column < result.length; column += 1) {
          const value = result[column] ?? 0
          if (value > floorOf(column) && value > largest) {
            largest = value
            target = column
          }
        }
        if (target < 0) break
        result[target] = (result[target] ?? 0) - 1
        total -= 1
      }
    }
    shrink((column) => minimum[column] ?? 3)
    shrink(() => 3)
    shrink(() => 1)
    return result
  })
  const tableWidth = () =>
    widths().reduce((sum, width) => sum + width, 0) + 2 * Math.max(0, columns() - 1)
  const rowLines = (cells: string[], tone: "header" | "body"): RenderedTableLine[] => {
    const wrapped = Array.from({ length: columns() }, (_, column) =>
      wrapStyledCell(cells[column] ?? "", widths()[column] ?? 4),
    )
    const height = Math.max(1, ...wrapped.map((lines) => lines.length))
    const result: RenderedTableLine[] = []
    for (let line = 0; line < height; line += 1) {
      const segments: InlineSegment[] = []
      for (let column = 0; column < columns(); column += 1) {
        if (column > 0) segments.push({ text: "  ", kind: "text" })
        const cell = wrapped[column]?.[line] ?? [{ text: "", kind: "text" }]
        segments.push(...padSegments(cell, widths()[column] ?? 4, props.align[column] ?? "left"))
      }
      result.push({ tone, segments })
    }
    return result
  }
  const lines = createMemo((): RenderedTableLine[] => {
    if (tableNeedsStack(columns(), contentWidth())) {
      const stacked: RenderedTableLine[] = []
      const rule = (): RenderedTableLine => ({
        text: "─".repeat(contentWidth()),
        tone: "rule",
      })
      for (const [rowIndex, cells] of props.rows.entries()) {
        if (rowIndex > 0) stacked.push(rule())
        for (let column = 0; column < columns(); column += 1) {
          if (column > 0) stacked.push(rule())
          const label = props.header[column] || `Column ${column + 1}`
          for (const cell of wrapStyledCell(label, contentWidth())) {
            stacked.push({ tone: "header", segments: cell })
          }
          for (const cell of wrapStyledCell(cells[column] ?? "", contentWidth())) {
            stacked.push({ tone: "body", segments: cell })
          }
        }
      }
      if (!props.rows.length) {
        for (let column = 0; column < columns(); column += 1) {
          if (column > 0) stacked.push(rule())
          const label = props.header[column] || `Column ${column + 1}`
          for (const cell of wrapStyledCell(label, contentWidth())) {
            stacked.push({ tone: "header", segments: cell })
          }
        }
      }
      return stacked
    }
    const result: RenderedTableLine[] = [
      { text: " ", tone: "rule" },
      ...rowLines(props.header, "header"),
      { text: "─".repeat(tableWidth()), tone: "rule" },
    ]
    for (const cells of props.rows) result.push(...rowLines(cells, "body"))
    result.push({ text: " ", tone: "rule" })
    return result
  })
  const cwd = () => store.session()?.cwd ?? store.workspacePath()
  const lineColor = (tone: RenderedTableLine["tone"]) =>
    tone === "rule" ? theme.markdownMarker : tone === "header" ? theme.markdownHeading : theme.text
  return (
    <Index each={lines()}>
      {(line) => (
        <text
          fg={lineColor(line().tone)}
          attributes={line().tone === "header" ? TextAttributes.BOLD : 0}
          width="100%"
          minWidth={0}
          flexShrink={0}
          wrapMode="none"
        >
          {line().segments
            ? renderInlineSegments(line().segments ?? [], theme, cwd())
            : (line().text ?? " ")}
        </text>
      )}
    </Index>
  )
}

const mermaidCache = new Map<string, MermaidArt | null>()
const MERMAID_CACHE_LIMIT = 32
const MERMAID_THROTTLE_MS = 120

function renderMermaidCached(source: string): MermaidArt | null {
  if (mermaidCache.has(source)) {
    const cached = mermaidCache.get(source) ?? null
    mermaidCache.delete(source)
    mermaidCache.set(source, cached)
    return cached
  }
  let art: MermaidArt | null = null
  try {
    art = renderMermaid(source)
  } catch {
    art = null
  }
  mermaidCache.set(source, art)
  if (mermaidCache.size > MERMAID_CACHE_LIMIT) {
    const oldest = mermaidCache.keys().next().value
    if (oldest !== undefined) mermaidCache.delete(oldest)
  }
  return art
}

function mermaidColor(theme: ReturnType<typeof useTheme>, role: Role) {
  switch (role) {
    case "border":
      return theme.border
    case "text":
      return theme.text
    case "edge":
      return theme.accent
    case "edgeLabel":
      return theme.muted
    case "title":
      return theme.markdownHeading
    default:
      return undefined
  }
}

function clipStyledRow(spans: Span[], width: number): Span[] {
  const limit = Math.max(0, Math.floor(width))
  const result: Span[] = []
  let used = 0
  for (const span of spans) {
    const size = Bun.stringWidth(span.text)
    if (used + size <= limit) {
      result.push(span)
      used += size
      continue
    }
    const remaining = limit - used
    if (remaining > 0) result.push({ ...span, text: clipCells(span.text, remaining) })
    break
  }
  return result
}

function MermaidBlockView(props: { lines: string[]; width: number; streaming: boolean }) {
  const theme = useTheme()
  const layout = useLayout()
  const source = createMemo(() => props.lines.join("\n"))
  const innerWidth = () => Math.max(2, Math.floor(props.width) - (layout === "next" ? 1 : 2))
  const [artState, setArtState] = createSignal<{ source: string; art: MermaidArt | null }>({
    source: source(),
    art: renderMermaidCached(source()),
  })
  let timer: ReturnType<typeof setTimeout> | undefined
  const clearTimer = () => {
    if (timer !== undefined) {
      clearTimeout(timer)
      timer = undefined
    }
  }
  createEffect(() => {
    const next = source()
    if (!props.streaming) {
      clearTimer()
      setArtState({ source: next, art: renderMermaidCached(next) })
      return
    }
    if (next === artState().source) return
    clearTimer()
    timer = setTimeout(() => {
      timer = undefined
      setArtState({ source: next, art: renderMermaidCached(next) })
    }, MERMAID_THROTTLE_MS)
  })
  onCleanup(clearTimer)
  const art = createMemo((): MermaidArt | null | undefined => {
    if (!props.streaming) return renderMermaidCached(source())
    const state = artState()
    return state.source === source() ? state.art : undefined
  })
  const fallback = createMemo(() =>
    sourceBox(source(), innerWidth()).styled.map((row) => clipStyledRow(row, innerWidth())),
  )
  const display = createMemo(() => {
    const value = art()
    if (value && value.width <= innerWidth()) {
      return { rows: value.styled, showLabel: true, caption: undefined, warnings: value.warnings }
    }
    return {
      rows: fallback(),
      showLabel: false,
      caption: value ? `diagram needs ${value.width} columns` : undefined,
      warnings: value?.warnings ?? [],
    }
  })
  return (
    <box
      flexDirection="column"
      width="100%"
      minWidth={0}
      backgroundColor={theme.panel}
      {...(layout === "next" ? {} : { border: ["left"] as const, borderColor: theme.accentAlt })}
      paddingLeft={1}
    >
      <Show when={display().showLabel}>
        <text fg={theme.markdownHeading} wrapMode="none">
          mermaid
        </text>
      </Show>
      <Index each={display().rows}>
        {(row) => (
          <text fg={theme.text} wrapMode="none">
            {row().map((span) => (
              <span style={{ fg: mermaidColor(theme, span.role) }}>{span.text}</span>
            ))}
          </text>
        )}
      </Index>
      <Show when={display().caption}>
        <text fg={theme.muted} wrapMode="word">
          {display().caption}
        </text>
      </Show>
      <Show when={display().warnings.length > 0}>
        <Index each={display().warnings}>
          {(warning) => (
            <text fg={theme.warning} wrapMode="word">
              {`warning: ${warning()}`}
            </text>
          )}
        </Index>
      </Show>
    </box>
  )
}

function HeadingView(props: { text: string; depth: number }) {
  const theme = useTheme()
  const store = useStore()
  return (
    <text
      fg={theme.markdownHeading}
      attributes={headingAttributes(props.depth)}
      width="100%"
      minWidth={0}
      flexShrink={0}
      wrapMode="word"
    >
      {inline(props.text || " ", theme, store.session()?.cwd ?? store.workspacePath())}
    </text>
  )
}

type LineTone = "text" | "code" | "heading" | "quote" | "rule"
type LineMarker = "marker" | "success" | "warning" | "quote"

type LineState = {
  body: string
  prefix: string
  tone: LineTone
  attributes: number
  marker: LineMarker
}

function LineView(props: {
  text: string
  code: boolean
  list?: LineBlock["list"]
  depth?: number
  width: number
}) {
  const theme = useTheme()
  const store = useStore()
  // Parse data, not JSX: appending to a paragraph must update the same Text
  // renderable, preserving selection and the viewport's layout anchor.
  const line = createMemo((): LineState => {
    const normal: LineState = {
      body: props.text,
      prefix: "",
      tone: "text",
      attributes: 0,
      marker: "marker",
    }
    if (props.code) {
      // markdownBlocks strips the single indentation prefix that makes a line
      // code; keep any remaining indentation for nested code content.
      return { ...normal, body: props.text, tone: "code" }
    }
    if (props.list === "continuation") return normal
    if (props.list === "bullet" || props.list === "task") {
      const bullet = /^(\s*)([-*+])\s+(.*)$/.exec(props.text)
      const indent = bullet?.[1] ?? ""
      const depth = props.depth ?? Math.min(4, Math.floor(indent.replace(/\t/g, "    ").length / 2))
      const indentPrefix = "  ".repeat(depth)
      if (props.list === "task") {
        const task = /^\[( |x|X)\]\s+(.*)$/.exec(bullet?.[3] ?? props.text)
        const checked = (task?.[1] ?? "").toLowerCase() === "x"
        return {
          ...normal,
          prefix: `${indentPrefix}${checked ? "☑" : "☐"} `,
          body: task ? (task[2] ?? "") : (bullet?.[3] ?? props.text),
          marker: checked ? "success" : "warning",
        }
      }
      const glyph = depth === 0 ? "•" : depth === 1 ? "◦" : "▪"
      return {
        ...normal,
        prefix: `${indentPrefix}${glyph} `,
        body: bullet?.[3] ?? props.text,
      }
    }
    if (props.list === "ordered") {
      const ordered = /^(\s*)(\d+)[.)]\s+(.*)$/.exec(props.text)
      const depth = props.depth ?? Math.min(4, Math.floor((ordered?.[1]?.length ?? 0) / 2))
      return {
        ...normal,
        prefix: `${"  ".repeat(depth)}${ordered?.[2] ?? "1"}. `,
        body: ordered?.[3] ?? props.text,
      }
    }
    if (props.list === "quote") {
      const quote = /^(\s*)((?:>\s?)+)(.*)$/.exec(props.text)
      const depth = props.depth ?? Math.max(1, (quote?.[2]?.match(/>/g) ?? []).length)
      return {
        ...normal,
        prefix: "│ ".repeat(depth),
        body: quote?.[3] ?? props.text,
        tone: "quote",
        marker: "quote",
      }
    }
    const heading = atxHeading(props.text)
    if (heading) {
      return {
        ...normal,
        body: heading.body,
        tone: "heading",
        attributes: headingAttributes(heading.depth),
      }
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(props.text.trim())) {
      return { ...normal, body: "─".repeat(Math.max(1, Math.floor(props.width))), tone: "rule" }
    }
    return normal
  })
  const color = () => {
    if (line().tone === "heading") return theme.markdownHeading
    if (line().tone === "code") return theme.markdownCode
    if (line().tone === "quote") return theme.markdownQuote
    if (line().tone === "rule") return theme.markdownMarker
    return theme.assistant
  }
  const prefixColor = () => {
    if (line().tone === "quote") return theme.markdownMarker
    if (line().marker === "success") return theme.success
    if (line().marker === "warning") return theme.warning
    return theme.markdownMarker
  }
  return (
    <text
      fg={color()}
      bg={line().tone === "code" ? theme.panel : undefined}
      attributes={line().attributes}
      width="100%"
      minWidth={0}
      flexGrow={0}
      flexShrink={0}
      wrapMode="word"
    >
      <span style={{ fg: prefixColor() }}>{line().prefix}</span>
      {line().tone === "code"
        ? line().body || " "
        : inline(line().body || " ", theme, store.session()?.cwd ?? store.workspacePath())}
    </text>
  )
}

function BlockView(props: { block: MarkdownBlock; width: number; streaming: boolean }) {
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
        <PrismCodeBlock
          lines={code().lines}
          language={code().language}
          label={code().label}
          width={props.width}
        />
      </Match>
      <Match when={props.block.kind === "mermaid"}>
        <MermaidBlockView lines={mermaid().lines} width={props.width} streaming={props.streaming} />
      </Match>
      <Match when={props.block.kind === "heading"}>
        <HeadingView text={heading().text} depth={heading().depth} />
      </Match>
      <Match when={props.block.kind === "line"}>
        <LineView
          text={line().text}
          code={line().code}
          list={line().list}
          depth={line().depth}
          width={props.width}
        />
      </Match>
    </Switch>
  )
}

function blankBlock(block: MarkdownBlock): boolean {
  return block.kind === "line" && !block.code && !block.list && block.text.trim() === ""
}

export function MarkdownText(props: { content: string; streaming: boolean }) {
  const dimensions = useDimensions()
  let root: BoxRenderable | undefined
  const [measuredWidth, setMeasuredWidth] = createSignal<number>()
  const contentWidth = () => {
    const terminal = Math.max(2, Math.floor(dimensions().width))
    const measured = measuredWidth()
    return Math.max(2, measured && measured > 0 ? measured : terminal)
  }
  const updateWidth = () => {
    const next = root?.width
    if (!next || next <= 0) return
    const floor = Math.max(2, Math.floor(next))
    if (floor !== measuredWidth()) setMeasuredWidth(floor)
  }
  const rows = createMemo(() => classifyMarkdown(props.content))
  const blocks = createMemo(() => {
    const compact: MarkdownBlock[] = []
    let previousBlank = false
    for (const block of markdownBlocks(rows())) {
      const blank = blankBlock(block)
      if (blank && previousBlank) continue
      compact.push(block)
      previousBlank = blank
    }
    while (compact.length > 0) {
      const first = compact[0]
      if (!first || !blankBlock(first)) break
      compact.shift()
    }
    while (compact.length > 0) {
      const last = compact[compact.length - 1]
      if (!last || !blankBlock(last)) break
      compact.pop()
    }
    return compact
  })

  return (
    <Show when={props.content.length > 0 || props.streaming}>
      <box
        ref={(node) => {
          root = node
        }}
        onSizeChange={updateWidth}
        flexDirection="column"
        width="100%"
        minWidth={0}
        flexGrow={0}
        flexShrink={0}
      >
        <Index each={blocks()}>
          {(block) => (
            <BlockView block={block()} width={contentWidth()} streaming={props.streaming} />
          )}
        </Index>
      </box>
    </Show>
  )
}

type InlineStyle = {
  fg?: string
  bold?: boolean
  italic?: boolean
  underline?: boolean
  strikethrough?: boolean
}

function renderInlineSegments(
  segments: InlineSegment[],
  theme: ReturnType<typeof useTheme>,
  cwd: string,
) {
  return segments.map((segment) => {
    if (segment.kind === "image") {
      return <span style={{ fg: theme.accentAlt }}>{`▧ ${segment.text || "image"}`}</span>
    }
    const isCode = segment.kind === "code"
    const isLink = segment.href !== undefined
    const isStrike = segment.kind === "strike" || segment.strike === true
    const isBold = segment.kind === "bold" || segment.kind === "bolditalic" || segment.bold === true
    const isItalic =
      segment.kind === "italic" || segment.kind === "bolditalic" || segment.italic === true
    const style: InlineStyle = {}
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

function inline(value: string | null | undefined, theme: ReturnType<typeof useTheme>, cwd: string) {
  return renderInlineSegments(parseInline(value ?? ""), theme, cwd)
}
