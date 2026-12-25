import { expect, test } from "bun:test"
import { RGBA, type ScrollBoxRenderable } from "@opentui/core"
import { testRender } from "@opentui/solid"

import { TuiStore } from "../src/state"
import { baseTheme } from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { DiffView, parseUnifiedDiff } from "../src/ui/DiffView"
import { diffModeLabel } from "../src/ui/prism"

function color(value: string | undefined): string {
  if (typeof value !== "string") throw new Error("expected a concrete theme color")
  return value
}

for (const width of [80, 140]) {
  test(`diff has padding, muted row backgrounds and icon-free headers at ${width} columns`, async () => {
    const store = new TuiStore()
    const theme = baseTheme("siwah-dark")
    store.theme(theme)
    setActiveStore(store)
    setActiveTheme(theme)
    const setup = await testRender(
      () => (
        <DiffView
          path="math_utils.py"
          patch={
            "--- a/math_utils.py\n+++ b/math_utils.py\n@@ -1 +1 @@\n-return a - b\n+return a + b\n"
          }
        />
      ),
      { width, height: 12 },
    )
    try {
      await setup.renderOnce()
      const frame = setup.captureCharFrame()
      expect(frame).toContain(width >= 120 ? "split" : "unified")
      const header = frame.split("\n").find((line) => line.includes("math_utils.py"))
      expect(header).not.toMatch(/[✓◇▾▸●]/)
      const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
      const added = spans.filter((item) => item.bg.equals(RGBA.fromHex(color(theme.diffAddedBg))))
      const removed = spans.filter((item) =>
        item.bg.equals(RGBA.fromHex(color(theme.diffRemovedBg))),
      )
      expect(added.some((item) => item.text.includes("return"))).toBe(true)
      expect(removed.some((item) => item.text.includes("return"))).toBe(true)
      expect(spans.some((item) => /[+-]/.test(item.text))).toBe(true)
    } finally {
      setup.renderer.destroy()
    }
  })
}

test("added and removed diff lines paint the whole row", async () => {
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(
    () => (
      <DiffView
        path="math_utils.py"
        patch={
          "--- a/math_utils.py\n+++ b/math_utils.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n"
        }
      />
    ),
    { width: 80, height: 12 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureSpans()
    const lines = frame.lines.map((line) => line.spans.map((span) => span.text).join(""))
    const added = frame.lines[lines.findIndex((line) => line.includes("return a + b"))]
    const removed = frame.lines[lines.findIndex((line) => line.includes("return a - b"))]
    expect(added).toBeDefined()
    expect(removed).toBeDefined()
    expect(
      added?.spans.some((span) => span.bg.equals(RGBA.fromHex(color(theme.diffAddedBg)))),
    ).toBe(true)
    expect(
      removed?.spans.some((span) => span.bg.equals(RGBA.fromHex(color(theme.diffRemovedBg)))),
    ).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("collapsed long diffs still show changed rows with backgrounds", async () => {
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const patch = [
    "--- a/big.py",
    "+++ b/big.py",
    "@@ -1,4 +1,6 @@",
    " context one",
    "-old line",
    "+new line one",
    "+new line two",
    "+new line three",
    " context two",
  ].join("\n")
  const setup = await testRender(() => <DiffView path="big.py" patch={patch} />, {
    width: 100,
    height: 20,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureSpans()
    const text = frame.lines.map((line) => line.spans.map((span) => span.text).join(""))
    expect(text.join("\n")).toContain("more lines")
    const added = frame.lines[text.findIndex((line) => line.includes("new line one"))]
    const removed = frame.lines[text.findIndex((line) => line.includes("old line"))]
    expect(
      added?.spans.some((span) => span.bg.equals(RGBA.fromHex(color(theme.diffAddedBg)))),
    ).toBe(true)
    expect(
      removed?.spans.some((span) => span.bg.equals(RGBA.fromHex(color(theme.diffRemovedBg)))),
    ).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded diffs navigate hunks without closing the patch", async () => {
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(
    () => (
      <scrollbox id="patch-scroll" width="100%" height="100%">
        <DiffView
          path="parser.ts"
          expanded
          patch={"@@ -1 +1 @@\n-old one\n+new one\n@@ -7 +7 @@\n-old two\n+new two"}
        />
      </scrollbox>
    ),
    { width: 90, height: 24 },
  )
  try {
    await setup.renderOnce()
    const initial = setup.captureCharFrame().split("\n")
    const y = initial.findIndex((line) => line.includes("Hunk 1/2"))
    expect(y).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.click(initial[y].indexOf("] next") + 1, y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Hunk 2/2")
    setup.mockInput.pressKey("[")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Hunk 1/2")
    expect(setup.captureCharFrame()).toContain("+ new two")
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded split diffs navigate hunks", async () => {
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(
    () => (
      <scrollbox id="patch-scroll" width="100%" height="100%">
        <DiffView
          path="parser.ts"
          expanded
          patch={"@@ -1 +1 @@\n-old one\n+new one\n@@ -7 +7 @@\n-old two\n+new two"}
        />
      </scrollbox>
    ),
    { width: 140, height: 24 },
  )
  try {
    await setup.renderOnce()
    const initial = setup.captureCharFrame()
    expect(initial).toContain("split")
    const lines = initial.split("\n")
    const y = lines.findIndex((line) => line.includes("Hunk 1/2"))
    expect(y).toBeGreaterThanOrEqual(0)
    await setup.mockMouse.click(lines[y].indexOf("] next") + 1, y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Hunk 2/2")
    setup.mockInput.pressKey("[")
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("Hunk 1/2")
  } finally {
    setup.renderer.destroy()
  }
})

test("split diff headers align with the code columns", async () => {
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(
    () => <DiffView path="math_utils.py" patch={"@@ -1 +1 @@\n-return a - b\n+return a + b"} />,
    { width: 140, height: 12 },
  )
  try {
    await setup.renderOnce()
    const lines = setup.captureCharFrame().split("\n")
    const header = lines.find((line) => line.includes("Before") && line.includes("After"))
    const code = lines.find(
      (line) => line.includes("return a - b") && line.includes("return a + b"),
    )
    expect(header).toBeDefined()
    expect(code).toBeDefined()
    expect(header?.indexOf("Before")).toBe(code?.indexOf("return a - b"))
    expect(header?.indexOf("After")).toBe(code?.indexOf("return a + b"))
  } finally {
    setup.renderer.destroy()
  }
})

test("split hunk and meta rows fill the row with the unified text inset", async () => {
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(
    () => (
      <DiffView
        path="demo.py"
        patch={"@@ -1 +1 @@\n-old value\n+new value\n\\ No newline at end of file"}
      />
    ),
    { width: 140, height: 14 },
  )
  try {
    await setup.renderOnce()
    const hunkBg = RGBA.fromHex(color(theme.diffHunkBg))
    const hunkFg = RGBA.fromHex(color(theme.diffHunkText))
    const metaFg = RGBA.fromHex(color(theme.diffMetaText))
    const panelAlt = RGBA.fromHex(color(theme.panelAlt))
    const checkRows = () => {
      const frame = setup.captureSpans()
      const header = frame.lines.find((line) =>
        line.spans.some((span) => span.text.includes("demo.py")),
      )
      const rowWidth = header?.spans
        .filter((span) => span.bg.equals(panelAlt))
        .reduce((width, span) => width + span.width, 0)
      expect(rowWidth).toBeGreaterThan(0)
      const hunk = frame.lines.find((line) =>
        line.spans.some((span) => span.text.includes("@@ -1 +1 @@")),
      )
      expect(hunk).toBeDefined()
      const hunkText = hunk?.spans.find((span) => span.text.includes("@@"))
      expect(hunkText?.bg.equals(hunkBg)).toBe(true)
      expect(hunkText?.fg.equals(hunkFg)).toBe(true)
      expect(
        hunk?.spans
          .filter((span) => span.bg.equals(hunkBg))
          .reduce((width, span) => width + span.width, 0),
      ).toBe(rowWidth)
      const meta = frame.lines.find((line) =>
        line.spans.some((span) => span.text.includes("No newline")),
      )
      expect(meta).toBeDefined()
      const metaText = meta?.spans.find((span) => span.text.includes("No newline"))
      expect(metaText?.bg.equals(hunkBg)).toBe(true)
      expect(metaText?.fg.equals(metaFg)).toBe(true)
      expect(
        meta?.spans
          .filter((span) => span.bg.equals(hunkBg))
          .reduce((width, span) => width + span.width, 0),
      ).toBe(rowWidth)
      return setup.captureCharFrame()
    }
    const splitFrame = checkRows()
    const splitHunkLine = splitFrame.split("\n").find((line) => line.includes("@@ -1 +1 @@"))
    const splitHunkColumn = splitHunkLine?.indexOf("@@")

    const headerLine = splitFrame.split("\n").find((line) => line.includes("split · auto"))
    const headerRow = splitFrame.split("\n").indexOf(headerLine ?? "")
    await setup.mockMouse.click((headerLine?.indexOf("split · auto") ?? 0) + 1, headerRow)
    await setup.renderOnce()
    const unifiedFrame = checkRows()
    expect(unifiedFrame).toContain("unified")
    const unifiedHunkLine = unifiedFrame.split("\n").find((line) => line.includes("@@ -1 +1 @@"))
    expect(splitHunkColumn).toBeGreaterThan(0)
    expect(splitHunkColumn).toBe(unifiedHunkLine?.indexOf("@@"))
  } finally {
    setup.renderer.destroy()
  }
})

test("wrapped diff lines align continuations under the code column", async () => {
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  for (const [label, code] of [
    ["ascii", `const message = ${"alpha beta gamma delta ".repeat(4)} END_MARKER`],
    ["cjk and emoji", `const note = "界面非常长的目录 ${"界面".repeat(16)} 😀😀😀" END_MARKER`],
  ] as const) {
    const patch = `@@ -1 +1 @@\n-${code}\n+${code}`
    const setup = await testRender(() => <DiffView path="demo.ts" patch={patch} />, {
      width: 60,
      height: 18,
    })
    try {
      await setup.renderOnce()
      const lines = setup.captureCharFrame().split("\n")
      const firstCodeLine = lines.find((line) => line.includes("const"))
      const codeColumn = firstCodeLine?.indexOf("const")
      expect(codeColumn).toBeGreaterThan(0)
      const continuation = lines.find((line) => line.includes("END_MARKER"))
      expect(continuation, `${label} should wrap onto another line`).toBeDefined()
      expect(continuation?.search(/\S/), `${label} continuation column`).toBe(codeColumn)
    } finally {
      setup.renderer.destroy()
    }
  }
})

test("diff mode labels avoid duplicate effective modes and explain split limits", async () => {
  expect(diffModeLabel("unified", 140, 115)).toBe("unified")
  expect(diffModeLabel("split", 140, 115)).toBe("split")
  expect(diffModeLabel("auto", 140, 115)).toBe("split · auto")
  expect(diffModeLabel("split", 80, 70)).toBe("unified · split needs ≥100 cols")

  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(
    () => <DiffView path="demo.py" patch={"@@ -1 +1 @@\n-old value\n+new value"} />,
    { width: 140, height: 12 },
  )
  try {
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    expect(frame).toContain("split · auto")
    let lines = frame.split("\n")
    let headerRow = lines.findIndex((line) => line.includes("split · auto"))
    await setup.mockMouse.click(lines[headerRow].indexOf("split · auto") + 1, headerRow)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toContain("unified")
    expect(frame).not.toContain("unified · unified")
    lines = frame.split("\n")
    headerRow = lines.findIndex((line) => line.includes("demo.py"))
    await setup.mockMouse.click(lines[headerRow].indexOf("unified") + 1, headerRow)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toContain("split")
    expect(frame).not.toContain("split · auto")
    await setup.resize(60, 12)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toContain("unified · split needs ≥100 cols")
  } finally {
    setup.renderer.destroy()
  }
})

test("multi-file patches hide raw git metadata and label each file", async () => {
  const patch = [
    "diff --git a/alpha.ts b/alpha.ts",
    "index 1111111..2222222 100644",
    "--- a/alpha.ts",
    "+++ b/alpha.ts",
    "@@ -1 +1 @@",
    "-old alpha",
    "+new alpha",
    "diff --git a/beta.ts b/beta.ts",
    "index 3333333..4444444 100644",
    "--- a/beta.ts",
    "+++ b/beta.ts",
    "@@ -1 +1 @@",
    "-old beta",
    "+new beta",
  ].join("\n")
  const rows = parseUnifiedDiff(patch)
  expect(rows.some((row) => row.text.includes("diff --git"))).toBe(false)
  expect(rows.some((row) => row.text.startsWith("index "))).toBe(false)
  expect(rows.filter((row) => row.file === "alpha.ts")).toHaveLength(1)
  expect(rows.filter((row) => row.file === "beta.ts")).toHaveLength(1)

  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(() => <DiffView path="multi" patch={patch} expanded />, {
    width: 80,
    height: 18,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).not.toContain("diff --git")
    expect(frame).not.toContain("index 1111111")
    expect(frame).toContain("alpha.ts")
    expect(frame).toContain("beta.ts")
    expect(frame).toContain("+2")
    expect(frame).toContain("-2")
  } finally {
    setup.renderer.destroy()
  }
})

test("long diffs truncate at 600 displayed rows and say so", async () => {
  const lines = ["@@ -0,0 +1,650 @@"]
  for (let index = 0; index < 650; index += 1) lines.push(`+line ${index}`)
  for (let index = 0; index < 5; index += 1) lines.push(`-hidden remove ${index}`)
  const patch = lines.join("\n")
  const displayed = parseUnifiedDiff(patch).slice(0, 600)
  const added = displayed.filter((row) => row.kind === "add").length
  const removed = displayed.filter((row) => row.kind === "remove").length
  const store = new TuiStore()
  const theme = baseTheme("siwah-dark")
  store.theme(theme)
  setActiveStore(store)
  setActiveTheme(theme)
  const setup = await testRender(
    () => (
      <scrollbox id="patch-scroll" width="100%" height="100%">
        <DiffView path="big.py" patch={patch} expanded />
      </scrollbox>
    ),
    { width: 80, height: 20 },
  )
  try {
    await setup.renderOnce()
    const top = setup.captureCharFrame()
    expect(top).toContain(`+${added}`)
    expect(top).toContain(`-${removed}`)
    const scroll = setup.renderer.root.findDescendantById("patch-scroll") as ScrollBoxRenderable
    scroll.scrollTo(Infinity)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("truncated at 600 lines")
  } finally {
    setup.renderer.destroy()
  }
})
