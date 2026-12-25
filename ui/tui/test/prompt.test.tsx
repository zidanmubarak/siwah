import { expect, test } from "bun:test"
import { mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { testRender } from "@opentui/solid"

import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { PromptBox } from "../src/ui/PromptBox"

test("ctrl+n inserts a newline in the prompt", async () => {
  setActiveTheme(resolveTheme("siwah-dark", false))
  setActiveStore(new TuiStore())
  let value = ""
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx 1% · 1k tok · $0.000100"
        onChange={(next) => {
          value = next
        }}
        onSubmit={() => false}
        onReady={() => {}}
      />
    ),
    { width: 80, height: 10 },
  )
  try {
    await setup.renderOnce()
    setup.mockInput.typeText("line one")
    setup.mockInput.pressKey("n", { ctrl: true })
    setup.mockInput.typeText("line two")
    await setup.renderOnce()
    expect(value).toContain("line one")
    expect(value).toContain("line two")
    expect(value).toContain("\n")
  } finally {
    setup.renderer.destroy()
  }
})

test("four image chips stay visible inside a 40-column composer", async () => {
  const dir = mkdtempSync(join(tmpdir(), "siwah-chips-"))
  const files = [1, 2, 3, 4].map((index) => {
    const path = join(dir, `image-${index}.png`)
    writeFileSync(path, Buffer.from(`image fixture ${index}`))
    return path
  })
  setActiveTheme(resolveTheme("siwah-dark", false))
  setActiveStore(new TuiStore())
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx 1% · 1k tok · $0.000100"
        onChange={() => {}}
        onSubmit={() => false}
        onReady={() => {}}
      />
    ),
    { width: 40, height: 20 },
  )
  try {
    await setup.renderOnce()
    for (const file of files) await setup.mockInput.pasteBracketedText(file)
    await setup.renderOnce()
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    const rows = frame.split("\n")
    expect(rows.every((line) => Bun.stringWidth(line) <= 40)).toBe(true)
    expect((frame.match(/×/g) ?? []).length).toBe(4)
  } finally {
    setup.renderer.destroy()
    rmSync(dir, { recursive: true })
  }
})
