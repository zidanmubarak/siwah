import { expect, test } from "bun:test"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import type { Checkpoint } from "../src/api/client"
import {
  checkpointForTurn,
  isTurnCheckpoint,
  localCheckpointTime,
} from "../src/ui/checkpointLabels"
import { markdownHref } from "../src/ui/markdownLink"

test("only explicit unique checkpoint links permit turn restoration", () => {
  const old: Checkpoint = { id: "old", label: "initial", created_at: "2026-12-10T10:54:36+00:00" }
  const linked: Checkpoint = { ...old, id: "new", label: "initial:msg_abc" }
  expect(isTurnCheckpoint(old.label)).toBe(true)
  expect(isTurnCheckpoint(linked.label)).toBe(true)
  expect(isTurnCheckpoint("edit_file:call_x")).toBe(false)
  expect(checkpointForTurn([old], "msg_abc")).toBeUndefined()
  expect(checkpointForTurn([old, linked], "msg_abc")).toBe(linked)
  expect(checkpointForTurn([linked, { ...linked, id: "duplicate" }], "msg_abc")).toBeUndefined()
  expect(localCheckpointTime(old.created_at)).not.toContain("T10:54:36")
})

test("markdown destinations retain line anchors and reject unsafe schemes", () => {
  const root = mkdtempSync(join(tmpdir(), "siwah-link-"))
  try {
    mkdirSync(join(root, "docs"))
    writeFileSync(join(root, "docs", "CLI.md"), "hello")
    expect(markdownHref("docs/CLI.md#L455", root)).toMatch(/^file:.*CLI\.md#L455$/)
    expect(markdownHref("docs\\CLI.md#L455", root)).toMatch(/^file:.*CLI\.md#L455$/)
    expect(markdownHref("docs/CLI.md", "")).toBeNull()
    expect(markdownHref("https://example.com/docs", root)).toBe("https://example.com/docs")
    expect(markdownHref("javascript:alert(1)", root)).toBeNull()
    expect(markdownHref("file:///etc/passwd", root)).toBeNull()
    expect(markdownHref("../outside.txt", root)).toBeNull()
    expect(markdownHref("%2f%2fhost/share.txt", root)).toBeNull()
    expect(markdownHref("https://example.com/\u001b", root)).toBeNull()
  } finally {
    rmSync(root, { recursive: true, force: true })
  }
})
