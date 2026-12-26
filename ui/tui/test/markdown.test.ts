import { expect, test } from "bun:test"
import { mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import {
  classifyMarkdown,
  markdownBlocks as exportedBlocks,
  tableCells as exportedTableCells,
  parseInline,
} from "../src/ui/MarkdownText"
import { isTableSeparator, markdownBlocks, tableCells } from "../src/ui/markdownBlocks"
import { plainInline } from "../src/ui/markdownInline"
import { clearMarkdownLinkCache, markdownHref } from "../src/ui/markdownLink"

test("code fences toggle deterministically without leaking state", () => {
  const rows = classifyMarkdown("before\n```ts\nconst x = 1\n```\nafter\n")
  expect(rows[0]).toEqual({ text: "before", code: false })
  expect(rows[1]).toEqual({
    text: "const x = 1",
    code: true,
    lang: "typescript",
    label: "ts",
    fenceId: 1,
  })
  expect(rows[2]).toEqual({ text: "after", code: false })

  const second = classifyMarkdown("plain\n")
  expect(second[0]?.code).toBe(false)
})

test("pipe tables become table blocks", () => {
  const blocks = markdownBlocks(
    classifyMarkdown("| Requirement | Status |\n|---|---|\n| Server | OK |\n| Client | OK |\n"),
  )
  expect(blocks[0]).toEqual({
    kind: "table",
    header: ["Requirement", "Status"],
    rows: [
      ["Server", "OK"],
      ["Client", "OK"],
    ],
    align: ["left", "left"],
  })
})

test("table alignment markers and separator-less body rows", () => {
  const blocks = markdownBlocks(
    classifyMarkdown("Name | Score | Note\n:--- | :---: | ---:\nA | 10 | ok\nB | 9 | fine\n"),
  )
  expect(blocks[0]).toEqual({
    kind: "table",
    header: ["Name", "Score", "Note"],
    rows: [
      ["A", "10", "ok"],
      ["B", "9", "fine"],
    ],
    align: ["left", "center", "right"],
  })
})

test("fenced code groups into one code block", () => {
  const blocks = markdownBlocks(classifyMarkdown("before\n```py\na = 1\nb = 2\n```\nafter\n"))
  expect(blocks).toEqual([
    { kind: "line", text: "before", code: false },
    { kind: "code", lines: ["a = 1", "b = 2"], language: "python", label: "py" },
    { kind: "line", text: "after", code: false },
    { kind: "line", text: "", code: false },
  ])
})

test("empty and unlabeled fences are preserved with display labels", () => {
  expect(markdownBlocks(classifyMarkdown("```py\n```"))).toEqual([
    { kind: "code", language: "python", lines: [], label: "py" },
  ])
  expect(markdownBlocks(classifyMarkdown("```\n```"))).toEqual([
    { kind: "code", language: "text", lines: [] },
  ])
  expect(markdownBlocks(classifyMarkdown("```tsx\nconst x = 1\n```"))).toEqual([
    { kind: "code", language: "typescriptreact", lines: ["const x = 1"], label: "tsx" },
  ])
})

test("list continuations stay body text while indented code needs blank context", () => {
  const blocks = markdownBlocks(classifyMarkdown("- item\n    continuation\n\n    indented code\n"))
  expect(blocks[0]).toMatchObject({ kind: "line", text: "- item", list: "bullet", depth: 0 })
  expect(blocks[1]).toMatchObject({
    kind: "line",
    text: "    continuation",
    list: "continuation",
  })
  expect(blocks[3]).toMatchObject({ kind: "line", code: true, text: "indented code" })
})

test("indented code strips only one indentation level", () => {
  const blocks = markdownBlocks(
    classifyMarkdown("        nested code\n\t\tsecond tab\n\tindented code"),
  )
  expect(blocks).toEqual([
    { kind: "line", text: "    nested code", code: true },
    { kind: "line", text: "\tsecond tab", code: true },
    { kind: "line", text: "indented code", code: true },
  ])
})

test("table cells respect escaped pipes and pipes inside code spans", () => {
  const table = markdownBlocks(classifyMarkdown("| A | B |\n|---|---|\n| `x | y` | a \\| b |"))
  expect(table[0]).toMatchObject({
    kind: "table",
    header: ["A", "B"],
    rows: [["`x | y`", "a | b"]],
  })
  expect(tableCells("| `x | y` | a \\| b |")).toEqual(["`x | y`", "a | b"])
  expect(isTableSeparator("|---|---|")).toBe(true)
  expect(isTableSeparator("| `a | b` | c |")).toBe(false)
})

test("MarkdownText re-exports block helpers for existing consumers", () => {
  expect(exportedBlocks).toBe(markdownBlocks)
  expect(exportedTableCells).toBe(tableCells)
})

test("setext headings are recognized", () => {
  const blocks = markdownBlocks(classifyMarkdown("Title\n=====\n\nSubtitle\n--------\n"))
  expect(blocks[0]).toEqual({ kind: "heading", text: "Title", depth: 1 })
  expect(blocks[2]).toEqual({ kind: "heading", text: "Subtitle", depth: 2 })
})

test("inline markdown handles emphasis, code, strike and links", () => {
  expect(parseInline("*harness data*")).toEqual([{ text: "harness data", kind: "italic" }])
  expect(parseInline("**bold**")).toEqual([{ text: "bold", kind: "bold" }])
  expect(parseInline("`code`")).toEqual([{ text: "code", kind: "code" }])
  expect(parseInline("~~gone~~")).toEqual([{ text: "gone", kind: "strike" }])
  expect(parseInline("[docs](https://example.test)")).toEqual([
    { text: "docs", kind: "link", href: "https://example.test" },
  ])
})

test("inline markdown handles images, autolinks and bare urls", () => {
  expect(parseInline("![diagram](https://example.test/a.png)")).toEqual([
    { text: "diagram", kind: "image", href: "https://example.test/a.png" },
  ])
  expect(parseInline("<https://example.test>")).toEqual([
    { text: "https://example.test", kind: "link", href: "https://example.test" },
  ])
  expect(parseInline("see https://example.test/docs now")).toEqual([
    { text: "see ", kind: "text" },
    { text: "https://example.test/docs", kind: "link", href: "https://example.test/docs" },
    { text: " now", kind: "text" },
  ])
})

test("inline markdown tolerates missing text", () => {
  expect(parseInline(undefined)).toEqual([])
  expect(parseInline(null)).toEqual([])
})

test("inline markdown keeps surrounding text", () => {
  expect(parseInline("Level 0-1 changes *harness data* only.")).toEqual([
    { text: "Level 0-1 changes ", kind: "text" },
    { text: "harness data", kind: "italic" },
    { text: " only.", kind: "text" },
  ])
  expect(parseInline("plain text")).toEqual([{ text: "plain text", kind: "text" }])
})

test("inline markdown preserves identifiers, math, escapes and nested spans", () => {
  expect(parseInline("use read_file and write_file now")).toEqual([
    { text: "use read_file and write_file now", kind: "text" },
  ])
  expect(parseInline("__init__ and foo_bar_baz")).toEqual([
    { text: "__init__ and foo_bar_baz", kind: "text" },
  ])
  expect(parseInline("2 * 3 * 4")).toEqual([{ text: "2 * 3 * 4", kind: "text" }])
  expect(parseInline("\\*not italic\\*")).toEqual([{ text: "*not italic*", kind: "text" }])
  expect(parseInline("**bold with `code`**")).toEqual([
    { text: "bold with ", kind: "bold" },
    { text: "code", kind: "code", bold: true },
  ])
  expect(parseInline("[**bold** link](https://example.test/a_(b))")).toEqual([
    { text: "bold", kind: "bold", href: "https://example.test/a_(b)" },
    { text: " link", kind: "link", href: "https://example.test/a_(b)" },
  ])
  expect(parseInline("see https://example.test/docs.")).toEqual([
    { text: "see ", kind: "text" },
    { text: "https://example.test/docs", kind: "link", href: "https://example.test/docs" },
    { text: ".", kind: "text" },
  ])
})

test("inline markdown handles variable backtick runs and underscore emphasis", () => {
  expect(parseInline("``a ` b``")).toEqual([{ text: "a ` b", kind: "code" }])
  expect(parseInline("_italic_ and __bold text__")).toEqual([
    { text: "italic", kind: "italic" },
    { text: " and ", kind: "text" },
    { text: "bold text", kind: "bold" },
  ])
})

test("inline delimiter matching preserves nested and ambiguous emphasis", () => {
  expect(parseInline("*a *b*")).toEqual([
    { text: "*a ", kind: "text" },
    { text: "b", kind: "italic" },
  ])
  expect(parseInline("**a*x**")).toEqual([{ text: "a*x", kind: "bold" }])
  expect(parseInline("foo*bar*baz")).toEqual([
    { text: "foo", kind: "text" },
    { text: "bar", kind: "italic" },
    { text: "baz", kind: "text" },
  ])
  expect(parseInline("**a*x*y*")).toEqual([
    { text: "**a", kind: "text" },
    { text: "x", kind: "italic" },
    { text: "y*", kind: "text" },
  ])
  expect(parseInline("**a *b***")).toEqual([
    { text: "a ", kind: "bold" },
    { text: "b", kind: "bolditalic" },
  ])
  expect(parseInline("**a*x*b**")).toEqual([
    { text: "a", kind: "bold" },
    { text: "x", kind: "bolditalic" },
    { text: "b", kind: "bold" },
  ])
})

test("unmatched inline delimiters parse in linear time", () => {
  const line = "*a ".repeat(8_000)
  const started = performance.now()
  const segments = parseInline(line)
  const elapsed = performance.now() - started
  expect(segments).toEqual([{ text: line, kind: "text" }])
  expect(elapsed).toBeLessThan(1_000)
})

test("plainInline strips inline markup", () => {
  expect(plainInline("**bold** and [link](https://example.test) and `code`")).toBe(
    "bold and link and code",
  )
})

test("markdownHref caches resolutions until cleared", () => {
  const root = mkdtempSync(join(tmpdir(), "siwah-inline-link-"))
  const file = join(root, "doc.md")
  writeFileSync(file, "hello")
  try {
    clearMarkdownLinkCache()
    const first = markdownHref("doc.md", root)
    expect(first).toMatch(/^file:.*doc\.md$/)
    rmSync(file)
    expect(markdownHref("doc.md", root)).toBe(first)
    clearMarkdownLinkCache()
    expect(markdownHref("doc.md", root)).toBeNull()
  } finally {
    clearMarkdownLinkCache()
    rmSync(root, { recursive: true, force: true })
  }
})

test("mermaid fences become a mermaid block", () => {
  const blocks = markdownBlocks(classifyMarkdown("```mermaid\nflowchart LR\nA --> B\n```\n"))
  expect(blocks[0]).toEqual({
    kind: "mermaid",
    lines: ["flowchart LR", "A --> B"],
  })
})

test("block context tracks ordered tasks and quotes", () => {
  const blocks = markdownBlocks(classifyMarkdown("1. first\n    second\n- [x] done\n> quoted\n"))
  expect(blocks[0]).toMatchObject({ kind: "line", list: "ordered", depth: 0 })
  expect(blocks[1]).toMatchObject({ kind: "line", list: "continuation" })
  expect(blocks[2]).toMatchObject({ kind: "line", list: "task", depth: 0 })
  expect(blocks[3]).toMatchObject({ kind: "line", list: "quote", depth: 1 })
})
