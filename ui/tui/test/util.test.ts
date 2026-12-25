import { expect, test } from "bun:test"
import { mkdtempSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import {
  diffCounts,
  ellipsis,
  formatTokens,
  formatToolArguments,
  isDiffLike,
  isQuickNote,
  loadPromptHistory,
  previewLines,
  savePromptHistory,
  toolCallSummary,
} from "../src/util"

test("quick notes are short single-line hash input while long text stays a prompt", () => {
  expect(isQuickNote("# remember this")).toBe(true)
  expect(isQuickNote("# Heading\n\nA long pasted prompt")).toBe(false)
  expect(isQuickNote(`# ${"x".repeat(9_000)}`)).toBe(false)
  expect(isQuickNote("ordinary prompt")).toBe(false)
})

test("ellipsis never exceeds the requested width", () => {
  expect(ellipsis("short", 10)).toBe("short")
  expect(ellipsis("abcdefghij", 5)).toHaveLength(5)
  expect(ellipsis("abcdefghij", 5)).toBe("abcd…")
  expect(ellipsis("abcdefghij", 1)).toBe("…")
})

test("previewLines bounds long output and reports hidden lines", () => {
  const output = Array.from({ length: 10_000 }, (_, index) => `line ${index + 1}`).join("\n")
  const compact = previewLines(output, 8)
  expect(compact.lines).toHaveLength(8)
  expect(compact.lines[0]).toBe("line 1")
  expect(compact.lines[7]).toBe("line 8")
  expect(compact.hidden).toBe(9_992)
  const expanded = previewLines(output, 200)
  expect(expanded.lines).toHaveLength(200)
  expect(expanded.hidden).toBe(9_800)
})

test("previewLines keeps short output intact", () => {
  const preview = previewLines("one\ntwo\nthree", 8)
  expect(preview.lines).toEqual(["one", "two", "three"])
  expect(preview.hidden).toBe(0)
  expect(previewLines("", 8)).toEqual({ lines: [], hidden: 0 })
})

test("diff helpers detect unified diffs and count changes", () => {
  const patch = [
    "--- a/file.py",
    "+++ b/file.py",
    "@@ -1,2 +1,2 @@",
    "-old",
    "+new",
    " context",
  ].join("\n")
  expect(isDiffLike(patch)).toBe(true)
  expect(isDiffLike("plain output\n@@ not a diff")).toBe(false)
  expect(diffCounts(patch)).toEqual({ added: 1, removed: 1 })
})

test("formatTokens keeps round values compact", () => {
  expect(formatTokens(999)).toBe("999")
  expect(formatTokens(1_500)).toBe("1.5k")
  expect(formatTokens(100_000)).toBe("100k")
  expect(formatTokens(1_000_000)).toBe("1M")
  expect(formatTokens(1_250_000)).toBe("1.3M")
  expect(formatTokens(null)).toBe("0")
})

test("toolCallSummary extracts readable fields", () => {
  expect(toolCallSummary("read_file", '{"path":"math_utils.py"}')).toBe("math_utils.py")
  expect(toolCallSummary("edit_file", '{"path":"src/app.py","old_string":"a"}')).toBe("src/app.py")
  expect(toolCallSummary("glob", '{"pattern":"**/*.ts"}')).toBe("**/*.ts")
  expect(toolCallSummary("bash", '{"command":"pytest -q"}')).toBe("$ pytest -q")
  expect(toolCallSummary("repo_map", '{"query":"hello","budget_tokens":2000}')).toBe("hello")
  expect(toolCallSummary("web_fetch", '{"url":"https://example.test"}')).toBe(
    "https://example.test",
  )
  expect(toolCallSummary("custom", "plain summary")).toBe("plain summary")
  expect(toolCallSummary("custom", "not json {")).toBe("not json {")
})

test("toolCallSummary humanizes every built-in tool category", () => {
  expect(
    toolCallSummary(
      "task",
      JSON.stringify({
        subagent_type: "explore",
        description: "Inspect parser",
        prompt: "x".repeat(1000),
      }),
    ),
  ).toBe("explore · Inspect parser")
  expect(
    toolCallSummary(
      "task",
      JSON.stringify({
        tasks: [
          { subagent_type: "explore", prompt: "secret-one" },
          { subagent_type: "review", prompt: "secret-two" },
        ],
      }),
    ),
  ).toBe("2 tasks · explore, review")
  expect(toolCallSummary("task", JSON.stringify({ subagent_type: "review", prompt: "x" }))).toBe(
    "review",
  )
  expect(toolCallSummary("self_status", "{}")).toBe("")
  expect(toolCallSummary("self_status", '{"anything":"ignored"}')).toBe("")
  expect(toolCallSummary("todo", JSON.stringify({ action: "update", items: [{ id: "1" }] }))).toBe(
    "update · 1 item",
  )
  expect(
    toolCallSummary(
      "todo",
      JSON.stringify({ action: "update", items: [{ id: "1" }, { id: "2" }] }),
    ),
  ).toBe("update · 2 items")
  expect(toolCallSummary("todo", JSON.stringify({ action: "update", id: "task-7" }))).toBe(
    "update · task-7",
  )
  expect(toolCallSummary("todo", "{}")).toBe("")
  expect(toolCallSummary("lsp_diagnostics", JSON.stringify({ path: "src/app.py" }))).toBe(
    "src/app.py",
  )
  for (const name of [
    "read_file",
    "write_file",
    "edit_file",
    "read_notebook",
    "edit_notebook",
    "list_dir",
    "view_image",
    "read_pdf",
    "lsp_definition",
    "lsp_hover",
    "lsp_rename",
  ])
    expect(toolCallSummary(name, JSON.stringify({ path: "src/app.py", line: 4 }))).toBe(
      "src/app.py",
    )
  expect(
    toolCallSummary("bash", JSON.stringify({ command: "npm test", workdir: "packages/web" })),
  ).toBe("$ cd packages/web && npm test")
  expect(toolCallSummary("bash", JSON.stringify({ command: "npm test", workdir: "  " }))).toBe(
    "$ npm test",
  )
  expect(
    toolCallSummary("execute_code", JSON.stringify({ code: `print('hi')\n${"x".repeat(200)}` })),
  ).toBe("print('hi')")
  expect(
    toolCallSummary("execute_code", JSON.stringify({ code: `${"a".repeat(100)}\nnext` })),
  ).toBe("a".repeat(80))
  expect(toolCallSummary("team", JSON.stringify({ action: "create_task", title: "Fix bug" }))).toBe(
    "Fix bug",
  )
  expect(toolCallSummary("team", JSON.stringify({ action: "spawn", name: "alice" }))).toBe("alice")
  expect(toolCallSummary("team", JSON.stringify({ action: "status" }))).toBe("status")
  expect(toolCallSummary("jobs", JSON.stringify({ action: "tail", job_id: "job_1" }))).toBe(
    "tail · job_1",
  )
  expect(toolCallSummary("jobs", JSON.stringify({ action: "list" }))).toBe("list")
  expect(toolCallSummary("verify", "{}")).toBe("")
  expect(toolCallSummary("verify", JSON.stringify({ unexpected: true }))).toBe("run checks")
  expect(
    toolCallSummary(
      "ask_user",
      JSON.stringify({ header: "Choose target", question: "Which target?\nMore detail" }),
    ),
  ).toBe("Choose target")
  expect(
    toolCallSummary("ask_user", JSON.stringify({ question: "Which target?\nMore detail" })),
  ).toBe("Which target?")
  expect(
    toolCallSummary(
      "ask_user",
      JSON.stringify({ questions: [{ header: "Scope", question: "Which files?" }] }),
    ),
  ).toBe("Scope")
  expect(toolCallSummary("ask_user", "{}")).toBe("")
})

test("toolCallSummary uses primary fields, action prefixes, and compact unknown labels", () => {
  expect(
    toolCallSummary("skill_manage", JSON.stringify({ action: "create", name: "my-skill" })),
  ).toBe("create · my-skill")
  expect(toolCallSummary("skill_view", JSON.stringify({ name: "my-skill" }))).toBe("my-skill")
  expect(toolCallSummary("lesson_search", JSON.stringify({ query: "parser bugs" }))).toBe(
    "parser bugs",
  )
  expect(toolCallSummary("recall", JSON.stringify({ query: "earlier decision" }))).toBe(
    "earlier decision",
  )
  expect(toolCallSummary("glob", JSON.stringify({ pattern: "**/*.ts" }))).toBe("**/*.ts")
  expect(toolCallSummary("grep", JSON.stringify({ pattern: "def foo" }))).toBe("def foo")
  expect(toolCallSummary("web_search", JSON.stringify({ query: "docs" }))).toBe("docs")
  expect(
    toolCallSummary("browser", JSON.stringify({ action: "navigate", url: "https://example.test" })),
  ).toBe("navigate · https://example.test")
  expect(toolCallSummary("mcp", JSON.stringify({ action: "add", name: "notes" }))).toBe(
    "add · notes",
  )
  expect(toolCallSummary("mcp", JSON.stringify({ action: "list" }))).toBe("list")
  expect(toolCallSummary("tool_output", JSON.stringify({ handle: "call_1" }))).toBe("call_1")
  expect(
    toolCallSummary("web_search", JSON.stringify({ description: "Search docs", query: "ignored" })),
  ).toBe("Search docs")
  expect(toolCallSummary("profile_read", "{}")).toBe("")
  expect(toolCallSummary("memory_review", "{}")).toBe("")
  expect(toolCallSummary("skill_list", "{}")).toBe("")
  const memory = toolCallSummary("memory_write", JSON.stringify({ content: "x".repeat(2000) }))
  expect(memory.startsWith("{")).toBe(false)
  expect(memory.startsWith("content=")).toBe(true)
  expect(memory.length).toBe(500)
  expect(memory.endsWith("…")).toBe(true)
  expect(
    toolCallSummary(
      "profile_write",
      JSON.stringify({ language: "English", stack: "Python", testing: "pytest" }),
    ),
  ).toBe("language=English · stack=Python · testing=pytest")
  expect(toolCallSummary("custom", "{}")).toBe("")
  expect(toolCallSummary("custom", JSON.stringify({ title: "t", description: "d" }))).toBe("d")
  expect(toolCallSummary("custom", JSON.stringify({ pattern: "p", path: "x.py" }))).toBe("p")
  expect(toolCallSummary("custom", JSON.stringify({ action: "open", path: "src/x.py" }))).toBe(
    "open · src/x.py",
  )
  expect(
    toolCallSummary(
      "custom",
      JSON.stringify({ alpha: "one", beta: 2, gamma: true, delta: "ignored" }),
    ),
  ).toBe("alpha=one · beta=2 · gamma=true")
  expect(toolCallSummary("custom", JSON.stringify({ meta: { x: 1 }, items: [1, 2] }))).toBe("")
  expect(toolCallSummary("custom", JSON.stringify({ blob: "x".repeat(2000) }))).toBe(
    `blob=${"x".repeat(494)}…`,
  )
  expect(toolCallSummary("custom", "  plain summary  ")).toBe("plain summary")
  expect(toolCallSummary("custom", '{"path":"src/x.py"')).toBe('{"path":"src/x.py"')
})

test("formatToolArguments formats objects without JSON parsing", () => {
  expect(
    formatToolArguments("task", {
      subagent_type: "explore",
      description: "Inspect parser",
      prompt: "x".repeat(1000),
    }),
  ).toBe("explore · Inspect parser")
  expect(formatToolArguments("self_status", {})).toBe("")
  expect(formatToolArguments("bash", { command: "npm test", workdir: "packages/web" })).toBe(
    "$ cd packages/web && npm test",
  )
  expect(formatToolArguments("custom", { path: "src/x.py", action: "open" })).toBe(
    "open · src/x.py",
  )
})

test("prompt history persists per project", () => {
  const home = mkdtempSync(join(tmpdir(), "siwah-history-"))
  const projectA = join(home, "project-a")
  const projectB = join(home, "project-b")
  try {
    savePromptHistory(projectA, ["first prompt", "second prompt"], home)
    savePromptHistory(projectB, ["other project prompt"], home)
    expect(loadPromptHistory(projectA, home)).toEqual(["first prompt", "second prompt"])
    expect(loadPromptHistory(projectB, home)).toEqual(["other project prompt"])
    savePromptHistory(projectA, ["second prompt", "third prompt"], home)
    expect(loadPromptHistory(projectA, home)).toEqual(["second prompt", "third prompt"])
  } finally {
    rmSync(home, { recursive: true, force: true })
  }
})
