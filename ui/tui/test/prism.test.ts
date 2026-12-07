import { expect, test } from "bun:test"
import {
  classifyMarkdown,
  diffLayout,
  nextDiffMode,
  normalizeLanguage,
  prismColor,
} from "../src/ui/prism"
import { highlightLine } from "../src/ui/syntax"

const theme = {
  name: "obsidian-dark",
  dark: true,
  text: "text",
  accent: "accent",
  success: "success",
  dim: "dim",
  warning: "warning",
  muted: "muted",
  accentAlt: "accentAlt",
  user: "user",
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

test("prism palette is scoped to Obsidian dark", () => {
  expect(prismColor(theme, "keyword")).toBe("#C6A0DA")
  expect(prismColor(theme, "function")).toBe("#8AADF4")
  expect(prismColor(theme, "type")).toBe("#8BD5CA")
  expect(prismColor(theme, "number")).toBe("#F5A97F")
  expect(prismColor({ ...theme, name: "mono" }, "keyword")).toBe("accent")
  expect(prismColor({ ...theme, dark: false }, "function")).toBe("user")
})

test("diff mode respects actual content width and cycles predictably", () => {
  expect(diffLayout("auto", 140, 115)).toBe("split")
  expect(diffLayout("auto", 140, 80)).toBe("unified")
  expect(diffLayout("unified", 140, 115)).toBe("unified")
  expect(diffLayout("split", 115, 105)).toBe("split")
  expect(diffLayout("split", 80, 70)).toBe("unified")
  expect(nextDiffMode(nextDiffMode(nextDiffMode("auto")))).toBe("auto")
})
