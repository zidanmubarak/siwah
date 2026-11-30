import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { App } from "../src/ui/App"

const forward = "--- a/example.txt\n+++ b/example.txt\n@@ -1 +1 @@\n-before\n+after\n"
const inverse = "--- a/example.txt\n+++ b/example.txt\n@@ -1 +1 @@\n-after\n+before\n"
const refreshed = "--- a/example.txt\n+++ b/example.txt\n@@ -1 +1 @@\n-removed\n+remaining\n"

test("changes reviews the inverse hunk before applying the exact selection", async () => {
  const store = new TuiStore()
  store.session({
    id: "session",
    title: "Review",
    cwd: "D:/fixture",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  let undone = false
  let listReads = 0
  store.reviewChanges = async (_scope, checkpoint, path, end) => {
    if (path) {
      expect({ checkpoint, path, end }).toEqual({
        checkpoint: "base",
        path: "example.txt",
        end: "end",
      })
    } else {
      listReads += 1
    }
    return {
      scope: "turn",
      files: [
        {
          path: "example.txt",
          status: "M",
          patch: path ? (undone ? refreshed : forward) : "",
          truncated: false,
        },
      ],
      base: "base",
      end: "end",
      available: true,
      truncated: false,
    }
  }
  const calls: unknown[][] = []
  store.selectedUndo = async (action, base, end, path, hunk, token) => {
    calls.push([action, base, end, path, hunk, token])
    if (action === "choices") return { hunks: ["@@ -1 +1 @@"] }
    if (action === "preview") return { hunks: [], patch: inverse, token: "preview-token" }
    undone = true
    return { hunks: [], checkpoint_id: "backup" }
  }
  store.openDialog({ type: "changes", scope: "turn" })

  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 30,
  })
  async function frameContains(text: string) {
    for (let attempt = 0; attempt < 12; attempt += 1) {
      await ui.renderOnce()
      if (ui.captureCharFrame().includes(text)) return
      await Bun.sleep(5)
    }
    expect(ui.captureCharFrame()).toContain(text)
  }
  try {
    await frameContains("example.txt")
    ui.mockInput.pressEnter()
    await frameContains("Undo file or hunk")
    ui.mockInput.pressKey("u")
    await frameContains("Hunk 1")
    ui.mockInput.pressArrow("down")
    ui.mockInput.pressEnter()
    await frameContains("apply this inverse change")
    expect(calls.map(([action]) => action)).toEqual(["choices", "preview"])
    expect(calls[1]).toEqual(["preview", "base", "end", "example.txt", 0, undefined])
    ui.mockInput.pressEnter()
    await frameContains("backup checkpoint")
    expect(calls[2]).toEqual(["apply", "base", "end", "example.txt", 0, "preview-token"])
    expect(listReads).toBe(2)
    await frameContains("remaining")
  } finally {
    ui.renderer.destroy()
  }
})
