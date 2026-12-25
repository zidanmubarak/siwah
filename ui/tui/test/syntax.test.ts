import { expect, test } from "bun:test"

import { highlightLine, highlightLines, type SyntaxKind } from "../src/ui/syntax"

function kinds(line: string, filetype: string): SyntaxKind[] {
  return highlightLine(line, filetype)
    .filter((segment) => segment.text.trim().length > 0)
    .map((segment) => segment.kind)
}

test("python highlighting marks definitions, strings and comments", () => {
  expect(kinds("def add(a, b):  # sum", "python")).toEqual([
    "keyword",
    "function",
    "punctuation",
    "text",
    "punctuation",
    "text",
    "punctuation",
    "punctuation",
    "comment",
  ])
  expect(kinds('message = "hello"', "python")).toEqual(["text", "punctuation", "string"])
  expect(kinds("return 42", "python")).toEqual(["keyword", "number"])
})

test("javascript highlighting marks keywords, strings and comments", () => {
  expect(kinds("const value = `hello` // note", "typescript")).toEqual([
    "keyword",
    "text",
    "punctuation",
    "string",
    "comment",
  ])
  expect(kinds("function run() {}", "javascript")).toEqual([
    "keyword",
    "function",
    "punctuation",
    "punctuation",
    "punctuation",
    "punctuation",
  ])
})

test("plain text stays unstyled", () => {
  expect(kinds('name = "siwah" 3', "text")).toEqual(["text"])
})

test("language rules cover c, rust, bash, go, css and numeric literals", () => {
  expect(highlightLine("#include <stdio.h>", "c").some((s) => s.kind === "string")).toBe(true)
  expect(highlightLine("#[derive(Debug)]", "rust")[0]?.kind).not.toBe("comment")
  expect(
    highlightLine("if [ -f x ]; then echo hi; fi", "bash").some((s) => s.kind === "keyword"),
  ).toBe(true)
  expect(
    highlightLine("const x = 0xff; let n = 1e9; let m = 1_000", "typescript")
      .filter((s) => s.kind === "number")
      .map((s) => s.text),
  ).toEqual(["0xff", "1e9", "1_000"])
  expect(highlightLine("// comment", "go")[0]?.kind).toBe("comment")
  expect(highlightLine("#fff { color: red }", "css")[0]?.kind).not.toBe("comment")
})

test("typescript keywords include newer assertions and declarations", () => {
  for (const word of [
    "as",
    "satisfies",
    "readonly",
    "enum",
    "namespace",
    "declare",
    "abstract",
    "keyof",
    "infer",
  ]) {
    expect(highlightLine(word, "typescript")[0]?.kind).toBe("keyword")
  }
})

test("uppercase constants are not styled as types", () => {
  const segments = highlightLine("const MAX_SIZE = 10", "typescript")
  expect(segments.find((s) => s.text === "MAX_SIZE")?.kind).toBe("text")
  expect(
    highlightLine("class Widget {}", "typescript").find((s) => s.text === "Widget")?.kind,
  ).toBe("type")
})

test("highlightLines carries multiline state and resets between calls", () => {
  const lines = highlightLines(['"""doc', "inside", '"""'], "python")
  expect(lines[1]?.every((s) => s.kind === "string")).toBe(true)
  expect(lines.map((segments) => segments.map((s) => s.text).join(""))).toEqual([
    '"""doc',
    "inside",
    '"""',
  ])

  const comment = highlightLines(["/* start", "middle", "end */ return 1"], "c")
  expect(comment[1]?.every((s) => s.kind === "comment")).toBe(true)
  expect(comment[2]?.find((s) => s.text === "return")?.kind).toBe("keyword")
  expect(comment[2]?.find((s) => s.text === "1")?.kind).toBe("number")

  const template = highlightLines(
    ["const text = `start", "middle", "end`; const n = 1"],
    "typescript",
  )
  expect(template[1]?.every((s) => s.kind === "string")).toBe(true)
  expect(template[2]?.find((s) => s.text === "n")?.kind).toBe("text")
  expect(template[2]?.find((s) => s.text === "1")?.kind).toBe("number")
  expect(highlightLine("inside", "python").every((s) => s.kind === "text")).toBe(true)
})

test("json and markdown use language-specific markers", () => {
  const json = highlightLine('{"ok": true, "n": 2}', "json")
  expect(json.find((s) => s.text === "true")?.kind).toBe("keyword")
  expect(json.some((s) => s.kind === "string")).toBe(true)
  expect(highlightLine("# heading", "markdown")[0]?.kind).not.toBe("comment")
  expect(highlightLine("# heading", "md")[0]?.kind).not.toBe("comment")
  const html = highlightLines(["<!-- start", "middle", "end -->"], "markdown")
  expect(html[1]?.every((s) => s.kind === "comment")).toBe(true)
})
