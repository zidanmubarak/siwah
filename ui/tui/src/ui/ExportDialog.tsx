import { writeFile } from "node:fs/promises"
import { join } from "node:path"
import { useKeyboard, useRenderer } from "@opentui/solid"
import { createResource, createSignal, For, Show } from "solid-js"
import type { ExportFormat } from "../api/client"
import { copyText } from "../util"
import { useStore, useTheme } from "./context"
import { Modal } from "./Modal"

const PREVIEW_LIMIT = 12_000

export function ExportDialog(props: { format: ExportFormat }) {
  const store = useStore()
  const theme = useTheme()
  const renderer = useRenderer()
  const directory = store.workspacePath()
  const [error, setError] = createSignal("")
  const [saving, setSaving] = createSignal(false)
  const [saved, setSaved] = createSignal("")
  const [data] = createResource(async () => {
    try {
      return await store.previewExport(props.format)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    }
  })
  const save = async () => {
    const value = data()
    if (!value || saving() || saved()) return
    if (!/^siwah-[a-z0-9_.-]+$/i.test(value.filename)) {
      setError("Invalid export file name.")
      return
    }
    const target = join(directory, value.filename)
    setSaving(true)
    setError("")
    try {
      await writeFile(target, value.content, { encoding: "utf8", flag: "wx", mode: 0o600 })
      setSaved(target)
      store.notify(`Saved ${value.filename}`, "success")
    } catch (cause) {
      const code = (cause as NodeJS.ErrnoException).code
      setError(
        code === "EEXIST"
          ? "The export file already exists. Copy the content or rename the file."
          : String(cause),
      )
    } finally {
      setSaving(false)
    }
  }
  const copy = () => {
    const value = data()
    if (!value) return
    let copied = false
    try {
      copied = renderer.isOsc52Supported() && renderer.copyToClipboardOSC52(value.content)
    } catch {
      // The local clipboard is another option when the terminal refuses OSC52.
    }
    if (copied || copyText(value.content)) store.notify("Export copied", "success")
    else setError("Could not copy the export. Save it to a file.")
  }
  useKeyboard((key) => {
    if (key.ctrl || key.meta || key.shift) return
    if (key.name === "return") {
      key.stopPropagation()
      void save()
    } else if (key.name === "c") {
      key.stopPropagation()
      copy()
    }
  })
  return (
    <Modal
      title={props.format === "handoff" ? "session handoff" : `export · ${props.format}`}
      width={86}
      height={25}
    >
      <Show when={data.loading}>
        <text fg={theme.muted}>Preparing preview…</text>
      </Show>
      <Show when={error()}>
        <text fg={theme.error} wrapMode="word">
          {error()}
        </text>
      </Show>
      <Show when={data()}>
        {(value) => (
          <box flexDirection="column">
            <text fg={theme.accent} onMouseDown={() => void save()}>
              {saved() ? "Export saved" : saving() ? "Saving…" : "Enter save · C copy · Esc close"}
            </text>
            <text fg={theme.muted} wrapMode="word">
              {saved() || join(directory, value().filename)}
            </text>
            <For each={value().warnings}>
              {(warning) => (
                <text fg={theme.warning} wrapMode="word">
                  {warning}
                </text>
              )}
            </For>
            <text fg={theme.text} wrapMode="word">
              {value().content.slice(0, PREVIEW_LIMIT)}
              {value().content.length > PREVIEW_LIMIT
                ? "\n… preview shortened · save to keep the full export"
                : ""}
            </text>
          </box>
        )}
      </Show>
    </Modal>
  )
}
