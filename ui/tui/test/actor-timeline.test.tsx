import { expect, test } from "bun:test"
import { RGBA } from "@opentui/core"
import { testRender } from "@opentui/solid"
import { createSignal } from "solid-js"
import type { ActorEvent } from "../src/actorEvents"
import { TuiStore } from "../src/state"
import { resolveTheme, type ThemeColor } from "../src/theme"
import { ActorTimeline } from "../src/ui/ActorTimeline"
import { setActiveStore, setActiveTheme } from "../src/ui/context"

function ready() {
  const store = new TuiStore()
  store.theme(resolveTheme("obsidian-dark", false))
  setActiveStore(store)
  setActiveTheme(store.theme())
  return store
}

function concrete(color: ThemeColor, label: string): string {
  if (typeof color !== "string") throw new Error(`expected concrete ${label}`)
  return color
}

test("message events render markdown reports", async () => {
  ready()
  const events: ActorEvent[] = [
    { kind: "message", id: "report", text: "# Report\n\n- finding", done: true },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={80} />, {
    width: 80,
    height: 12,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Report")
    expect(frame).toContain("finding")
    expect(frame).not.toContain("# Report")
    expect(frame).not.toContain("- finding")
  } finally {
    setup.renderer.destroy()
  }
})

test("tool events show compact rows and expand formatted JSON output", async () => {
  ready()
  const events: ActorEvent[] = [
    {
      kind: "tool",
      id: "read-state",
      name: "read_file",
      summary: "src/state.ts",
      status: "ok",
      output: '{"ok":true}',
      durationMs: 12,
    },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={90} />, {
    width: 90,
    height: 16,
  })
  try {
    await setup.renderOnce()
    const collapsed = setup.captureCharFrame()
    expect(collapsed).toMatch(/●\s+read\s+src\/state\.ts/)
    expect(collapsed).toContain("12ms")
    expect(collapsed).not.toContain('"ok": true')
    const row = setup.renderer.root.findDescendantById("actor-tool-read-state")
    if (!row) throw new Error("Missing tool event row")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    const expanded = setup.captureCharFrame()
    expect(expanded).toContain('"ok": true')
    expect(expanded).toContain("output · json · 3 lines")
    expect(expanded).toContain("copy")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).not.toContain('"ok": true')
  } finally {
    setup.renderer.destroy()
  }
})

test("expanded tool output stays expanded when events update", async () => {
  ready()
  const initial: ActorEvent[] = [
    {
      kind: "tool",
      id: "read-state",
      name: "read_file",
      summary: "src/state.ts",
      status: "running",
      output: '{"ok":false}',
    },
  ]
  const [events, setEvents] = createSignal(initial)
  const setup = await testRender(() => <ActorTimeline events={events()} width={90} />, {
    width: 90,
    height: 16,
  })
  try {
    await setup.renderOnce()
    const row = setup.renderer.root.findDescendantById("actor-tool-read-state")
    if (!row) throw new Error("Missing tool event row")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain('"ok": false')
    setEvents([
      {
        ...initial[0],
        status: "ok",
        output: '{"ok":true}',
        durationMs: 25,
      } as ActorEvent,
    ])
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain('"ok": true')
    expect(frame).toContain("25ms")
    expect(setup.renderer.root.findDescendantById("actor-tool-read-state")).toBe(row)
  } finally {
    setup.renderer.destroy()
  }
})

test("read_file events strip backend line numbers to one gutter", async () => {
  ready()
  const events: ActorEvent[] = [
    {
      kind: "tool",
      id: "read-numbered",
      name: "read_file",
      summary: "src/app.py",
      status: "ok",
      output: "   41  def add(a, b):\n   42      return a - b",
      durationMs: 4,
    },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={90} />, {
    width: 90,
    height: 14,
  })
  try {
    await setup.renderOnce()
    const row = setup.renderer.root.findDescendantById("actor-tool-read-numbered")
    if (!row) throw new Error("Missing tool event row")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    const lines = setup.captureCharFrame().split("\n")
    const firstRow = lines.find((line) => line.includes("def add(a, b):")) ?? ""
    expect(firstRow.match(/41/g)?.length ?? 0).toBe(1)
    const secondRow = lines.find((line) => line.includes("return a - b")) ?? ""
    expect(secondRow.match(/42/g)?.length ?? 0).toBe(1)
    expect(secondRow).not.toContain("42      return")
  } finally {
    setup.renderer.destroy()
  }
})

test("failed tool events show duplicated error output once when expanded", async () => {
  ready()
  const events: ActorEvent[] = [
    {
      kind: "tool",
      id: "fail-dup",
      name: "read_file",
      summary: "boom.py",
      status: "error",
      output: "assertion failed",
      error: "assertion failed",
    },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={80} />, {
    width: 80,
    height: 12,
  })
  try {
    await setup.renderOnce()
    const row = setup.renderer.root.findDescendantById("actor-tool-fail-dup")
    if (!row) throw new Error("Missing tool event row")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame.match(/assertion failed/g)?.length ?? 0).toBe(1)
  } finally {
    setup.renderer.destroy()
  }
})

test("tool errors expand with the shared error color", async () => {
  const store = ready()
  const theme = store.theme()
  const events: ActorEvent[] = [
    {
      kind: "tool",
      id: "bad-tool",
      name: "bash",
      summary: "bun test",
      status: "error",
      error: "assertion failed",
    },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={80} />, {
    width: 80,
    height: 12,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toMatch(/×\s+bash\s+bun test/)
    const row = setup.renderer.root.findDescendantById("actor-tool-bad-tool")
    if (!row) throw new Error("Missing tool event row")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("assertion failed")
    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const errorSpan = spans.find((span) => span.text.includes("assertion failed"))
    expect(errorSpan?.fg.equals(RGBA.fromHex(concrete(theme.error, "error")))).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("job events show a status row and shell output code block", async () => {
  ready()
  const events: ActorEvent[] = [
    {
      kind: "job",
      id: "tests",
      status: "completed",
      command: "pytest -q",
      lines: 2,
      exitCode: 0,
      outputTail: "3 passed",
    },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={80} />, {
    width: 80,
    height: 12,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toMatch(/● job pytest -q/)
    expect(frame).toContain("3 passed")
    expect(frame).toContain("exit 0")
    expect(frame).toContain("copy")
  } finally {
    setup.renderer.destroy()
  }
})

test("diff events render embedded DiffView rows", async () => {
  ready()
  const patch = "--- a/src/a.ts\n+++ b/src/a.ts\n@@ -1 +1 @@\n-oldValue\n+newValue\n"
  const events: ActorEvent[] = [{ kind: "diff", path: "src/a.ts", patch }]
  const setup = await testRender(() => <ActorTimeline events={events} width={90} />, {
    width: 90,
    height: 14,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Changes")
    expect(frame).toContain("oldValue")
    expect(frame).toContain("newValue")
  } finally {
    setup.renderer.destroy()
  }
})

test("error notices render in the theme error color", async () => {
  const store = ready()
  const theme = store.theme()
  const events: ActorEvent[] = [{ kind: "notice", tone: "error", text: "failed to parse" }]
  const setup = await testRender(() => <ActorTimeline events={events} width={60} />, {
    width: 60,
    height: 6,
  })
  try {
    await setup.renderOnce()
    expect(setup.captureCharFrame()).toContain("failed to parse")
    const spans = setup.captureSpans().lines.flatMap((line) => line.spans)
    const noticeSpan = spans.find((span) => span.text.includes("failed to parse"))
    expect(noticeSpan?.fg.equals(RGBA.fromHex(concrete(theme.error, "error")))).toBe(true)
  } finally {
    setup.renderer.destroy()
  }
})

test("trailing error row is suppressed when an error notice already contains it", async () => {
  ready()
  const events: ActorEvent[] = [{ kind: "notice", tone: "error", text: "subagent error: boom" }]
  const setup = await testRender(() => <ActorTimeline events={events} width={70} error="boom" />, {
    width: 70,
    height: 6,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame.match(/boom/g)?.length ?? 0).toBe(1)
    expect(frame).not.toContain("Error: boom")
  } finally {
    setup.renderer.destroy()
  }
})

test("trailing error row remains when it differs from error notices", async () => {
  ready()
  const events: ActorEvent[] = [{ kind: "notice", tone: "error", text: "boom" }]
  const setup = await testRender(
    () => <ActorTimeline events={events} width={70} error="later failure" />,
    { width: 70, height: 6 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("boom")
    expect(frame).toContain("Error: later failure")
  } finally {
    setup.renderer.destroy()
  }
})

test("empty events render sanitized legacy text", async () => {
  ready()
  const setup = await testRender(
    () => (
      <ActorTimeline
        events={[]}
        width={70}
        legacyText={"\x1b[31mLegacy line\x1b[0m\nsecond line"}
      />
    ),
    { width: 70, height: 8 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("Legacy line")
    expect(frame).toContain("second line")
    expect(frame).not.toContain("\x1b")
    expect(frame).not.toContain("[31m")
  } finally {
    setup.renderer.destroy()
  }
})

test("report fallback renders markdown only when no message event matches", async () => {
  ready()
  const report = "# Report\n\n- finding"
  const matched = await testRender(
    () => (
      <ActorTimeline
        events={[{ kind: "message", id: "message", text: report, done: true }]}
        reportText={report}
        width={80}
      />
    ),
    { width: 80, height: 12 },
  )
  try {
    await matched.renderOnce()
    const frame = matched.captureCharFrame()
    expect(frame).toContain("Report")
    expect(frame).toContain("finding")
    expect(frame.match(/finding/g)?.length ?? 0).toBe(1)
  } finally {
    matched.renderer.destroy()
  }

  const events: ActorEvent[] = [
    { kind: "tool", id: "read-a", name: "read_file", summary: "src/a.ts", status: "ok" },
  ]
  const fallback = await testRender(
    () => <ActorTimeline events={events} reportText={"# Final\n\n- result"} width={80} />,
    { width: 80, height: 12 },
  )
  try {
    await fallback.renderOnce()
    const frame = fallback.captureCharFrame()
    expect(frame).toContain("Final")
    expect(frame).toContain("result")
    expect(frame).not.toContain("# Final")
    expect(frame).not.toContain("- result")
    expect(frame.match(/result/g)?.length ?? 0).toBe(1)
  } finally {
    fallback.renderer.destroy()
  }
})

test("long report renders once when the last message is only a truncated prefix", async () => {
  ready()
  const report = "# Report\n\nPREFIX_ONLY Long findings with END_REPORT marker."
  const setup = await testRender(
    () => (
      <ActorTimeline
        events={[{ kind: "message", id: "m0", text: "# Report\n\nPREFIX_ONLY", done: true }]}
        reportText={report}
        reportTruncated
        width={80}
      />
    ),
    { width: 80, height: 12 },
  )
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("END_REPORT")
    expect(frame.match(/END_REPORT/g)?.length ?? 0).toBe(1)
    expect(frame.match(/PREFIX_ONLY/g)?.length ?? 0).toBe(1)
    expect(frame).toContain("report truncated")
  } finally {
    setup.renderer.destroy()
  }
})

test("narrow width wraps report rows and clips tool targets until expanded", async () => {
  ready()
  const events: ActorEvent[] = [
    {
      kind: "message",
      id: "report",
      text: "# Report\n\nA long finding that wraps across several narrow lines without exceeding the frame width.",
      done: true,
    },
    {
      kind: "tool",
      id: "inspect",
      name: "read_file",
      summary: "inspect the parser module for state handling details",
      status: "ok",
      output: '{"ok":true}',
      durationMs: 12,
    },
  ]
  const width = 60
  const setup = await testRender(() => <ActorTimeline events={events} width={width} />, {
    width,
    height: 24,
  })
  try {
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    for (const line of frame.split("\n")) {
      expect(Bun.stringWidth(line)).toBeLessThanOrEqual(width)
    }
    expect(frame).toContain("several")
    expect(frame).toContain("frame")
    expect(frame).toContain("read")
    expect(frame).not.toContain("inspect")
    const row = setup.renderer.root.findDescendantById("actor-tool-inspect")
    if (!row) throw new Error("Missing narrow tool row")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    for (const line of frame.split("\n")) {
      expect(Bun.stringWidth(line)).toBeLessThanOrEqual(width)
    }
    expect(frame.replace(/\s+/g, " ")).toContain(
      "inspect the parser module for state handling details",
    )
  } finally {
    setup.renderer.destroy()
  }
})

test("multiline shell commands stay one line until expanded", async () => {
  ready()
  const script = `bun -e '\nimport { TuiStore } from "./src/state.ts"\nconsole.log("question", 1)\n'`
  const events: ActorEvent[] = [
    {
      kind: "tool",
      id: "probe",
      name: "bash",
      summary: JSON.stringify({ command: script }),
      status: "ok",
      durationMs: 42,
    },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={72} />, {
    width: 72,
    height: 16,
  })
  try {
    await setup.renderOnce()
    let frame = setup.captureCharFrame()
    const rows = frame.split("\n").filter((line) => line.trim().length > 0)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatch(/●\s+bash\s+bun -e/)
    expect(rows[0]).toContain("42ms")
    expect(frame).not.toContain("console.log")
    const row = setup.renderer.root.findDescendantById("actor-tool-probe")
    if (!row) throw new Error("Missing shell probe row")
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).toContain("command")
    expect(frame).toContain("console.log")
    expect(frame).toContain("TuiStore")
    for (const line of frame.split("\n")) {
      expect(Bun.stringWidth(line)).toBeLessThanOrEqual(72)
    }
    await setup.mockMouse.click(row.x + 2, row.y)
    await setup.renderOnce()
    frame = setup.captureCharFrame()
    expect(frame).not.toContain("console.log")
    expect(frame).toContain("bun -e")
  } finally {
    setup.renderer.destroy()
  }
})

test("job output tail previews the last lines while copying the full tail", async () => {
  ready()
  const names = [
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
  ]
  const events: ActorEvent[] = [
    {
      kind: "job",
      id: "long-job",
      status: "completed",
      command: "pytest -q",
      lines: names.length,
      exitCode: 0,
      outputTail: names.join("\n"),
    },
  ]
  const setup = await testRender(() => <ActorTimeline events={events} width={80} />, {
    width: 80,
    height: 20,
  })
  try {
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(frame).toContain("… 4 earlier lines")
    expect(frame).toContain("last 8 of 12 lines")
    for (const name of names.slice(0, 4)) expect(frame).not.toContain(name)
    for (const name of names.slice(4)) expect(frame).toContain(name)
    expect(frame).toContain("copy")
  } finally {
    setup.renderer.destroy()
  }
})
