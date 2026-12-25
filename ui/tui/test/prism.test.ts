import { expect, test } from "bun:test"
import { baseTheme } from "../src/theme"
import {
  classifyMarkdown,
  diffLayout,
  nextDiffMode,
  normalizeLanguage,
  prismColor,
} from "../src/ui/prism"
import { highlightLine, highlightLines } from "../src/ui/syntax"

const theme = {
  ...baseTheme("siwah-dark"),
  name: "obsidian-dark",
}

test("fence languages and identities survive adjacent and incomplete fences", () => {
  const rows = classifyMarkdown("```ts\nconst x = 1\n```\n```ts\nconst y = 2\n```\n~~~py\nprint(x)")
  expect(rows.map((row) => [row.lang, row.fenceId, row.text])).toEqual([
    ["typescript", 1, "const x = 1"],
    ["typescript", 2, "const y = 2"],
    ["python", 3, "print(x)"],
  ])
  expect(classifyMarkdown("````md\n```\n````")[0]?.text).toBe("```")
  expect(classifyMarkdown("```py\n~~~\n```\nafter").map((row) => row.code)).toEqual([true, false])
})

test("aliases and lightweight highlighting preserve all source characters", () => {
  expect(normalizeLanguage("TSX")).toBe("typescriptreact")
  expect(normalizeLanguage("__proto__")).toBe("__proto__")
  const line = 'const result: string = render("جاوي 😀") // test'
  const tokens = highlightLine(line, "ts")
  expect(tokens.map((token) => token.text).join("")).toBe(line)
  expect(tokens.find((token) => token.text === "const")?.kind).toBe("keyword")
  expect(tokens.find((token) => token.text === "string")?.kind).toBe("type")
  expect(tokens.find((token) => token.text === "render")?.kind).toBe("function")
  expect(highlightLine("😀", "ts")).toEqual([{ text: "😀", kind: "text" }])
  expect(highlightLine("return 1", "text")).toEqual([{ text: "return 1", kind: "text" }])
})

test("block highlighting preserves source characters and isolates state", () => {
  const lines = ['doc = """line one', "line two", 'line three"""', "return 0xff"]
  const segments = highlightLines(lines, "py")
  expect(segments.map((row) => row.map((segment) => segment.text).join(""))).toEqual(lines)
  expect(segments[1]?.every((segment) => segment.kind === "string")).toBe(true)
  expect(segments[3]?.find((segment) => segment.text === "return")?.kind).toBe("keyword")
  expect(segments[3]?.find((segment) => segment.text === "0xff")?.kind).toBe("number")
  expect(highlightLine("line two", "py").find((segment) => segment.text === "line")?.kind).toBe(
    "text",
  )
})

test("prism colors read syntax tokens for every theme without a name special case", () => {
  const custom = {
    ...theme,
    syntaxKeyword: "#123456",
    syntaxString: "#234567",
    syntaxNumber: "#345678",
    syntaxFunction: "#456789",
    syntaxType: "#56789a",
    syntaxComment: "#6789ab",
    syntaxPunctuation: "#789abc",
  }
  expect(prismColor(custom, "keyword")).toBe("#123456")
  expect(prismColor(custom, "string")).toBe("#234567")
  expect(prismColor(custom, "number")).toBe("#345678")
  expect(prismColor(custom, "function")).toBe("#456789")
  expect(prismColor(custom, "type")).toBe("#56789a")
  expect(prismColor(custom, "comment")).toBe("#6789ab")
  expect(prismColor(custom, "punctuation")).toBe("#789abc")
  expect(prismColor(custom, "text")).toBe(custom.text)

  const obsidian = baseTheme("obsidian-dark")
  expect(prismColor(obsidian, "keyword")).toBe(obsidian.syntaxKeyword)
  expect(prismColor(obsidian, "function")).toBe(obsidian.syntaxFunction)
  expect(prismColor({ ...obsidian, name: "mono", syntaxKeyword: undefined }, "keyword")).toBe(
    undefined,
  )
})

test("diff mode respects actual content width and cycles predictably", () => {
  expect(diffLayout("auto", 140, 115)).toBe("split")
  expect(diffLayout("auto", 140, 80)).toBe("unified")
  expect(diffLayout("unified", 140, 115)).toBe("unified")
  expect(diffLayout("split", 115, 105)).toBe("split")
  expect(diffLayout("split", 80, 70)).toBe("unified")
  expect(nextDiffMode(nextDiffMode(nextDiffMode("auto")))).toBe("auto")
})
