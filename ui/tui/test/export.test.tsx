import { expect, test } from "bun:test"
import { mkdtemp, readFile, rmdir, unlink, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { App } from "../src/ui/App"

test("session export previews before saving and refuses to overwrite a file", async () => {
  const cwd = await mkdtemp(join(tmpdir(), "siwah-export-"))
  const filename = "siwah-ses_export.handoff.md"
  const target = join(cwd, filename)
  const store = new TuiStore()
  store.session({
    id: "ses_export",
    title: "Test export",
    cwd,
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  })
  store.previewExport = async (format) => {
    expect(format).toBe("handoff")
    return { filename, content: "# Handoff\n\nResume here.\n", warnings: [] }
  }
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 92,
    height: 28,
  })
  try {
    await ui.renderOnce()
    ui.mockInput.typeText("/handoff")
    ui.mockInput.pressEnter()
    await ui.renderOnce()
    expect(ui.captureCharFrame()).toContain("Resume here.")
    expect(await Bun.file(target).exists()).toBe(false)
    await writeFile(target, "keep this file")
    ui.mockInput.pressEnter()
    for (let attempt = 0; attempt < 20; attempt += 1) {
      await Bun.sleep(5)
      await ui.renderOnce()
      if (ui.captureCharFrame().includes("already exists")) break
    }
    expect(ui.captureCharFrame()).toContain("already exists")
    expect(await readFile(target, "utf8")).toBe("keep this file")
    await unlink(target)
    ui.mockInput.pressEnter()
    for (let attempt = 0; attempt < 20; attempt += 1) {
      await Bun.sleep(5)
      await ui.renderOnce()
      if (ui.captureCharFrame().includes("Export saved")) break
    }
    expect(await readFile(target, "utf8")).toBe("# Handoff\n\nResume here.\n")
  } finally {
    ui.renderer.destroy()
    await unlink(target).catch(() => undefined)
    await rmdir(cwd)
  }
})
