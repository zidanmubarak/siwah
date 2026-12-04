import { expect, test } from "bun:test"
import { mkdtempSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { testRender } from "@opentui/solid"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { setActiveStore, setActiveTheme } from "../src/ui/context"
import { imageMimeFromBytes, PromptBox } from "../src/ui/PromptBox"

test("image bytes are detected without a MIME hint", () => {
  const png = Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
  const jpeg = Uint8Array.from([0xff, 0xd8, 0xff, 0xe0])
  const gif = new TextEncoder().encode("GIF89a")
  const webp = new TextEncoder().encode("RIFF0000WEBP")
  const bmp = new TextEncoder().encode("BM")
  expect(imageMimeFromBytes(png)).toBe("image/png")
  expect(imageMimeFromBytes(jpeg)).toBe("image/jpeg")
  expect(imageMimeFromBytes(gif)).toBe("image/gif")
  expect(imageMimeFromBytes(webp)).toBe("image/webp")
  expect(imageMimeFromBytes(bmp)).toBe("image/bmp")
  expect(imageMimeFromBytes(new TextEncoder().encode("plain text"))).toBeNull()
})

test("pasted image path becomes an image token", async () => {
  const dir = mkdtempSync(join(tmpdir(), "siwah-img-"))
  const file = join(dir, "Screenshot 2026-11-16 114848.png")
  writeFileSync(
    file,
    Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
      "base64",
    ),
  )
  setActiveTheme(resolveTheme("siwah-dark", false))
  setActiveStore(new TuiStore())
  let value = ""
  const setup = await testRender(
    () => (
      <PromptBox
        mode="build"
        stats="ctx"
        onChange={(next) => {
          value = next
        }}
        onSubmit={() => false}
        onReady={() => {}}
      />
    ),
    { width: 100, height: 12 },
  )
  try {
    await setup.renderOnce()
    await setup.mockInput.pasteBracketedText(file)
    await setup.renderOnce()
    const frame = setup.captureCharFrame()
    expect(value).toContain("[Image 1]")
    expect(value).not.toContain(file)
    expect(frame).toContain("[Image 1]")
  } finally {
    setup.renderer.destroy()
  }
})
