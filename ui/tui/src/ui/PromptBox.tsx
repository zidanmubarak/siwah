import { execFile } from "node:child_process"
import { existsSync, readFileSync } from "node:fs"
import { basename } from "node:path"
import { fileURLToPath } from "node:url"

import type { TextareaRenderable } from "@opentui/core"
import {
  createHostClipboard,
  type HostClipboardService,
  RenderableEvents,
  TextAttributes,
} from "@opentui/core"
import { useKeyboard, usePaste } from "@opentui/solid"
import { createEffect, createMemo, createSignal, For, on, onCleanup, onMount, Show } from "solid-js"
import type { MessageAttachment } from "../api/client"
import type { PromptImage } from "../state"
import type { ThemeColor } from "../theme"
import { clipCells } from "../util"
import { useDimensions, useStore, useTheme, useTokens } from "./context"

function concreteColor(color: ThemeColor): color is string {
  return typeof color === "string" && color !== "transparent"
}

/** Badges use an explicit contrasting pair only when both colors exist; otherwise reverse default text. */
function badgeStyle(
  foreground: ThemeColor,
  background: ThemeColor,
): {
  fg: ThemeColor
  bg: ThemeColor
  attributes: number
} {
  if (concreteColor(foreground) && concreteColor(background)) {
    return { fg: foreground, bg: background, attributes: TextAttributes.BOLD }
  }
  return { fg: undefined, bg: undefined, attributes: TextAttributes.BOLD | TextAttributes.INVERSE }
}

export type PromptHandle = {
  setText: (value: string) => void
  restore: (value: string, attachments: MessageAttachment[]) => void
  empty: () => boolean
  clear: () => void
  focus: () => void
  blur: () => void
  value: () => string
  selection: () => string
  clearSelection: () => void
  pasteImage: () => void
  submit: () => void
}

export function PromptBox(props: {
  embedded?: boolean
  minimal?: boolean
  monolith?: boolean
  next?: boolean
  modeKey?: string
  layoutWidth?: number
  placeholder?: string
  mode: string
  stats: string
  statsColor?: ThemeColor
  onChange: (value: string) => void
  onSubmit: (
    value: string,
    images: PromptImage[],
  ) => boolean | undefined | Promise<boolean | undefined>
  onReady: (handle: PromptHandle) => void
  onHeightChange?: (height: number) => void
  onFocusChange?: (focused: boolean) => void
}) {
  const theme = useTheme()
  const tokens = useTokens()
  const store = useStore()
  const dimensions = useDimensions()
  const permission = () => store.permissionMode()
  const autoBadge = () => badgeStyle(theme.onWarning, theme.warning)
  const fileBadge = () =>
    badgeStyle(
      props.monolith ? theme.accent : theme.onAccent,
      props.monolith ? theme.selection : theme.accentAlt,
    )
  let area: TextareaRenderable | undefined
  const [value, setValue] = createSignal("")
  const [images, setImages] = createSignal<PromptImage[]>([])
  const [focused, setFocused] = createSignal(false)
  const focusChanged = (focus: boolean) => {
    setFocused(focus)
    props.onFocusChange?.(focus)
  }
  const onFocus = () => focusChanged(true)
  const onBlur = () => focusChanged(false)
  let revision = 0
  let submitting = false
  let disposed = false
  let ownershipRevision = 0
  const available = () => !disposed && !store.dialog() && !store.permission() && !store.question()
  const ownsInput = () => available() && Boolean(area?.focused)
  createEffect(() => {
    store.dialog()
    store.permission()
    store.question()
    ownershipRevision += 1
    if (!available()) area?.blur()
  })
  const draftDetails = new Map<string, { cursor: number; images: PromptImage[] }>()
  createEffect(
    on(store.draftTarget, (target, previous) => {
      if (!previous) return
      if (target.carry) {
        draftDetails.delete(previous.id)
        return
      }
      ownershipRevision += 1
      revision += 1
      draftDetails.set(previous.id, { cursor: area?.cursorOffset ?? 0, images: images() })
      const draft = draftDetails.get(target.id)
      const next = store.promptText()
      area?.setText(next)
      setValue(next)
      setImages(draft?.images ?? [])
      if (area) area.cursorOffset = draft?.cursor ?? 0
    }),
  )
  onCleanup(() => {
    disposed = true
    area?.off(RenderableEvents.FOCUSED, onFocus)
    area?.off(RenderableEvents.BLURRED, onBlur)
  })

  const addImage = (image: PromptImage): boolean => {
    if (images().some((item) => item.data === image.data)) return true
    if (images().length >= 4) {
      store.notify("At most 4 images per message", "warning")
      return false
    }
    if (image.data.length > 12_000_000) {
      store.notify("Image is too large (max ~9 MB)", "warning")
      return false
    }
    const token = `[Image ${images().length + 1}]`
    revision += 1
    setImages((current) => [...current, { ...image, token }])
    area?.insertText(`${token} `)
    const next = area?.plainText ?? value()
    setValue(next)
    props.onChange(next)
    return true
  }

  const removeImage = (image: PromptImage) => {
    if (!available()) return
    revision += 1
    setImages((current) => current.filter((item) => item.id !== image.id))
    if (!image.token) return
    const current = area?.plainText ?? value()
    const next = removeImageToken(current, image.token)
    area?.setText(next)
    setValue(next)
    props.onChange(next)
  }

  usePaste((event) => {
    if (!ownsInput()) return
    const detected = event.metadata?.kind === "binary" ? imageMimeFromBytes(event.bytes) : null
    const mime = detected ?? event.metadata?.mimeType ?? ""
    if (event.metadata?.kind === "binary" && mime.startsWith("image/")) {
      event.preventDefault()
      event.stopPropagation()
      addImage({
        id: `img_${Date.now()}`,
        mime,
        data: Buffer.from(event.bytes).toString("base64"),
        name: "pasted image",
      })
      return
    }
    const pasted = new TextDecoder().decode(event.bytes).trim()
    if (!pasted) return
    const attachments: PromptImage[] = []
    for (const raw of pasted.split(/\r?\n/).filter((line) => line.trim())) {
      const path = imageFilePath(raw)
      // Convert only all-image-path pastes. Mixed instructions stay raw text.
      if (!path) return
      try {
        const data = readFileSync(path).toString("base64")
        attachments.push({
          id: `img_${Date.now()}_${attachments.length}`,
          mime: imageMime(path),
          data,
          name: basename(path),
        })
      } catch {
        // A path that cannot be read stays as ordinary pasted text.
        return
      }
    }
    if (attachments.length === 0) return
    const newImages = attachments.filter(
      (attachment) => !images().some((image) => image.data === attachment.data),
    )
    if (images().length + newImages.length > 4) {
      store.notify("At most 4 images per message", "warning")
      return
    }
    if (newImages.some((image) => image.data.length > 12_000_000)) {
      store.notify("Image is too large (max ~9 MB)", "warning")
      return
    }
    event.preventDefault()
    event.stopPropagation()
    for (const attachment of attachments) addImage(attachment)
  })

  const pasteClipboardImage = (notifyEmpty = false) => {
    const owner = ownershipRevision
    void readClipboardImage().then((image) => {
      if (image && ownsInput() && owner === ownershipRevision) {
        addImage(image)
      } else if (notifyEmpty && ownsInput() && owner === ownershipRevision) {
        store.notify("No image found in the clipboard", "info")
      }
    })
  }

  useKeyboard((key) => {
    if (!ownsInput()) return
    if (key.name === "v" && (key.ctrl || (process.platform === "darwin" && key.meta))) {
      pasteClipboardImage()
    }
  })

  const handle: PromptHandle = {
    setText: (next: string) => {
      revision += 1
      area?.setText(next)
      setValue(next)
      props.onChange(next)
      area?.gotoBufferEnd()
      if (available()) area?.focus()
    },
    restore: (text, attachments) => {
      const restored = attachments.map((attachment, index) => ({
        ...attachment,
        id: crypto.randomUUID(),
        token: `[Image ${index + 1}]`,
      }))
      setImages(restored)
      const tokens = restored
        .map((image) => image.token)
        .filter((token) => !text.includes(token))
        .join(" ")
      handle.setText([text, tokens].filter(Boolean).join("\n"))
    },
    empty: () => !(area?.plainText ?? value()).trim() && images().length === 0,
    clear: () => handle.setText(""),
    focus: () => {
      if (available()) area?.focus()
    },
    blur: () => area?.blur(),
    value: () => area?.plainText ?? value(),
    selection: () => (area?.hasSelection() ? area.getSelectedText() : ""),
    clearSelection: () => {
      area?.clearSelection()
    },
    pasteImage: () => pasteClipboardImage(true),
    submit: () => void submit(),
  }

  onMount(() => {
    props.onReady(handle)
    handle.focus()
  })

  const submit = async () => {
    if (!ownsInput() || submitting) return
    const text = area?.plainText ?? value()
    if (text.endsWith("\\") && !text.endsWith("\\\\")) {
      const next = `${text.slice(0, -1)}\n`
      handle.setText(next)
      return
    }
    const submittedRevision = revision
    const submittedTarget = store.draftTarget().id
    const submittedImages = images()
    submitting = true
    try {
      const accepted = await props.onSubmit(text, submittedImages)
      if (disposed || accepted === false) return
      const target = store.draftTarget()
      if (target.id !== submittedTarget && !(submittedTarget === "" && target.carry)) return
      // Clear only the submitted revision, never newer typing or attachments.
      if (
        revision === submittedRevision ||
        ((area?.plainText ?? value()) === text && images() === submittedImages)
      ) {
        setImages([])
        handle.clear()
      }
    } catch (error) {
      if (!disposed) store.notify(error instanceof Error ? error.message : String(error), "error")
    } finally {
      submitting = false
      if (!disposed) handle.focus()
    }
  }

  const rowWidth = () => {
    const outer = props.layoutWidth ?? dimensions().width
    return Math.max(1, outer - (props.embedded ? 2 : 7))
  }
  const textWidth = () => Math.max(1, rowWidth() - (props.monolith ? 2 : 0))
  const imageNameWidth = () => {
    const count = Math.max(1, images().length)
    const available = rowWidth() - 11
    const preferred = Math.floor((rowWidth() - (count - 1) - 11 * count) / count)
    return Math.max(1, Math.min(Math.max(3, preferred), available))
  }
  const imageName = (image: PromptImage) =>
    clipCells(image.name ?? image.mime, imageNameWidth(), true)
  const imageChipWidth = (image: PromptImage) => 11 + Bun.stringWidth(imageName(image))
  const chipRows = createMemo(() => {
    const rows: PromptImage[][] = []
    let row: PromptImage[] = []
    let used = 0
    for (const image of images()) {
      const width = imageChipWidth(image)
      const next = row.length === 0 ? width : used + 1 + width
      if (row.length > 0 && next > rowWidth()) {
        rows.push(row)
        row = [image]
        used = width
      } else {
        row.push(image)
        used = next
      }
    }
    if (row.length > 0) rows.push(row)
    return rows
  })
  const height = () => {
    const usable = textWidth()
    const wrapped = value()
      .split("\n")
      .reduce((total, line) => total + Math.max(1, Math.ceil(Bun.stringWidth(line) / usable)), 0)
    const limit = Math.max(1, Math.min(8, Math.floor(dimensions().height / 4)))
    return Math.min(limit, wrapped)
  }
  const statusLine = () => {
    if (!props.next) return null
    const queued = store.queuedPrompts().length
    if (store.cancelling()) return { text: "cancelling run…", tone: "muted" as const }
    if (store.running()) {
      if (store.activeRunId()) {
        return queued > 0 ? { text: `${queued} queued`, tone: "warning" as const } : null
      }
      return { text: "starting run…", tone: "muted" as const }
    }
    if (queued > 0) return { text: `${queued} queued for the next run`, tone: "warning" as const }
    return null
  }
  createEffect(() => props.onHeightChange?.(height() + chipRows().length + (statusLine() ? 1 : 0)))
  // Match the direct-shell submit branch, including the attachment restriction.
  const shellInput = () => images().length === 0 && value().trimStart().startsWith("!")
  const modeTone = () => (props.mode === "plan" ? theme.warning : theme.accent)
  const modeHint = () =>
    shellInput() ? "shell · enter run" : `${props.modeKey ?? "tab"} switch mode`
  const showModeHint = () =>
    (props.layoutWidth ?? dimensions().width) >= Math.max(72, 54 + Bun.stringWidth(modeHint()))
  const modelWidth = () =>
    Math.max(
      4,
      Math.min(
        40,
        (props.layoutWidth ?? dimensions().width) -
          2 -
          Bun.stringWidth(props.mode) -
          2 -
          (permission() === "yolo" ? 6 : Bun.stringWidth(permission())) -
          6 -
          (showModeHint() ? Bun.stringWidth(modeHint()) + 2 : 0),
      ),
    )

  return (
    <box
      flexDirection="column"
      width="100%"
      flexShrink={0}
      paddingX={props.embedded ? 0 : 2}
      paddingBottom={0}
    >
      <box
        flexDirection="column"
        width="100%"
        border={props.embedded ? [] : ["left"]}
        borderStyle="rounded"
        borderColor={focused() ? theme.borderFocus : theme.border}
        backgroundColor={theme.panel}
        paddingX={1}
        onMouseDown={() => handle.focus()}
      >
        <Show when={!props.minimal && !props.monolith}>
          <box flexDirection="row" justifyContent="space-between" gap={1} height={1}>
            <box flexDirection="row" gap={1} minWidth={0}>
              <text fg={theme.accent} attributes={TextAttributes.BOLD} wrapMode="none">
                {"›"}
              </text>
              <text
                fg={props.mode === "plan" ? theme.warning : theme.text}
                attributes={TextAttributes.BOLD}
                wrapMode="none"
              >
                {props.mode}
              </text>
              <Show
                when={permission() === "yolo"}
                fallback={
                  <text
                    fg={permission() === "auto-edit" ? theme.warning : theme.muted}
                    wrapMode="none"
                  >
                    {permission()}
                  </text>
                }
              >
                <text
                  fg={autoBadge().fg}
                  bg={autoBadge().bg}
                  attributes={autoBadge().attributes}
                  wrapMode="none"
                >
                  {" AUTO "}
                </text>
              </Show>
            </box>
            <Show when={dimensions().width >= 78}>
              <text fg={props.statsColor ?? theme.dim} wrapMode="none" flexShrink={0}>
                {props.stats}
              </text>
            </Show>
          </box>
          <Show when={dimensions().width < 78}>
            <text fg={props.statsColor ?? theme.dim} wrapMode="none">
              {props.stats}
            </text>
          </Show>
        </Show>
        <box
          flexDirection="column"
          width="100%"
          height={chipRows().length}
          minHeight={chipRows().length}
          flexShrink={0}
        >
          <For each={chipRows()}>
            {(row) => (
              <box flexDirection="row" gap={1} height={1} width="100%" flexShrink={0}>
                <For each={row}>
                  {(image) => (
                    <box
                      flexDirection="row"
                      gap={1}
                      paddingX={1}
                      height={1}
                      flexShrink={0}
                      backgroundColor={theme.panelAlt}
                    >
                      <text
                        fg={fileBadge().fg}
                        bg={fileBadge().bg}
                        attributes={fileBadge().attributes}
                        wrapMode="none"
                      >
                        {" file "}
                      </text>
                      <text fg={theme.muted} wrapMode="none">
                        {imageName(image)}
                      </text>
                      <text fg={theme.muted} wrapMode="none" onMouseDown={() => removeImage(image)}>
                        {"×"}
                      </text>
                    </box>
                  )}
                </For>
              </box>
            )}
          </For>
        </box>
        <box
          flexDirection="row"
          width="100%"
          minWidth={0}
          flexShrink={0}
          marginTop={!props.monolith && props.embedded && !props.minimal ? 1 : 0}
        >
          <Show when={props.monolith}>
            <text
              fg={shellInput() ? theme.warning : focused() ? modeTone() : theme.dim}
              wrapMode="none"
              width={2}
              flexShrink={0}
            >
              {shellInput() ? "$ " : "› "}
            </text>
          </Show>
          <textarea
            ref={(node) => {
              area = node
              node.on(RenderableEvents.FOCUSED, onFocus)
              node.on(RenderableEvents.BLURRED, onBlur)
            }}
            width={props.monolith ? 0 : "100%"}
            flexGrow={props.monolith ? 1 : 0}
            minWidth={0}
            height={height()}
            minHeight={1}
            maxHeight={8}
            wrapMode="word"
            placeholder={
              props.placeholder ?? "Ask siwah to change something… (paste text or an image)"
            }
            placeholderColor={theme.muted}
            textColor={theme.text}
            focusedTextColor={theme.text}
            backgroundColor={theme.panel}
            focusedBackgroundColor={theme.panel}
            cursorColor={props.monolith ? modeTone() : theme.accent}
            keyBindings={[
              { name: "n", ctrl: true, action: "newline" },
              { name: "linefeed", action: "newline" },
              { name: "return", shift: true, action: "newline" },
              { name: "return", meta: true, action: "newline" },
              { name: "return", action: "submit" },
            ]}
            onSubmit={submit}
            onContentChange={() => {
              revision += 1
              const next = area?.plainText ?? ""
              setValue(next)
              props.onChange(next)
            }}
          />
        </box>
        <Show when={shellInput() && (!props.monolith || !showModeHint())}>
          <text fg={theme.warning} wrapMode="none">
            shell · enter run
          </text>
        </Show>
        <Show when={props.monolith}>
          <box
            flexDirection="row"
            justifyContent="space-between"
            alignItems="center"
            gap={1}
            height={1}
            marginTop={dimensions().height >= 26 ? 1 : 0}
            flexShrink={0}
          >
            <box flexDirection="row" gap={1} minWidth={0} flexShrink={1}>
              <text
                fg={modeTone()}
                bg={theme.selection}
                attributes={TextAttributes.BOLD}
                wrapMode="none"
                flexShrink={0}
              >
                {` ${props.mode} `}
              </text>
              <text fg={theme.dim} wrapMode="none" flexShrink={0}>
                ·
              </text>
              <text fg={theme.muted} wrapMode="none" minWidth={0} flexShrink={1}>
                {clipCells(
                  store.currentModel() === "not configured" ? "no model" : store.currentModel(),
                  modelWidth(),
                  true,
                )}
              </text>
              <text fg={theme.dim} wrapMode="none" flexShrink={0}>
                ·
              </text>
              <Show
                when={permission() === "yolo"}
                fallback={
                  <text
                    fg={permission() === "auto-edit" ? theme.warning : theme.muted}
                    wrapMode="none"
                    flexShrink={0}
                  >
                    {permission()}
                  </text>
                }
              >
                <text
                  fg={autoBadge().fg}
                  bg={autoBadge().bg}
                  attributes={autoBadge().attributes}
                  wrapMode="none"
                  flexShrink={0}
                >
                  {" AUTO "}
                </text>
              </Show>
            </box>
            <Show when={showModeHint()}>
              <text fg={theme.dim} wrapMode="none" flexShrink={0}>
                {modeHint()}
              </text>
            </Show>
          </box>
        </Show>
        <Show when={statusLine()}>
          {(line) => (
            <text
              fg={line().tone === "warning" ? tokens.warning : tokens.textTertiary}
              wrapMode="none"
            >
              {line().text}
            </text>
          )}
        </Show>
      </box>
    </box>
  )
}

function removeImageToken(text: string, token: string): string {
  const index = text.indexOf(token)
  if (index < 0) return text
  let start = index
  let end = index + token.length
  if (text[end] === " ") end += 1
  else if (text[start - 1] === " ") start -= 1
  return text.slice(0, start) + text.slice(end)
}

const imageExtensions: Record<string, string> = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".bmp": "image/bmp",
}

function imageMime(path: string): string {
  const extension = path.slice(path.lastIndexOf(".")).toLowerCase()
  return imageExtensions[extension] ?? "image/png"
}

function imageFilePath(value: string): string | null {
  let path = value
    .trim()
    .replace(/^["']|["']$/g, "")
    .trim()
  if (path.startsWith("file://")) {
    try {
      path = fileURLToPath(path)
    } catch {
      return null
    }
  }
  const extension = path.slice(path.lastIndexOf(".")).toLowerCase()
  if (!(extension in imageExtensions)) return null
  return existsSync(path) ? path : null
}

const CLIPBOARD_TYPES = [
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
  "image/bmp",
  "text/uri-list",
  "text/plain",
] as const

let hostClipboard: HostClipboardService | null | undefined

function clipboardService(): HostClipboardService | null {
  if (hostClipboard !== undefined) return hostClipboard
  try {
    hostClipboard = createHostClipboard({
      timeoutMs: 2_500,
      maxReadBytes: 16 * 1024 * 1024,
    })
  } catch {
    hostClipboard = null
  }
  return hostClipboard
}

export function imageMimeFromBytes(bytes: Uint8Array): string | null {
  const header = Buffer.from(bytes.subarray(0, 12))
  if (
    header.length >= 8 &&
    header[0] === 0x89 &&
    header[1] === 0x50 &&
    header[2] === 0x4e &&
    header[3] === 0x47
  ) {
    return "image/png"
  }
  if (header.length >= 2 && header[0] === 0xff && header[1] === 0xd8) return "image/jpeg"
  if (header.length >= 4 && header.toString("ascii", 0, 4) === "GIF8") return "image/gif"
  if (
    header.length >= 12 &&
    header.toString("ascii", 0, 4) === "RIFF" &&
    header.toString("ascii", 8, 12) === "WEBP"
  ) {
    return "image/webp"
  }
  if (header.length >= 2 && header[0] === 0x42 && header[1] === 0x4d) return "image/bmp"
  return null
}

function imageFromText(text: string): PromptImage | null {
  for (const line of text.split(String.fromCharCode(10))) {
    const path = imageFilePath(line)
    if (!path) continue
    try {
      return {
        id: `img_${Date.now()}`,
        mime: imageMime(path),
        data: readFileSync(path).toString("base64"),
        name: basename(path),
      }
    } catch {
      return null
    }
  }
  return null
}

async function readNativeClipboardImage(): Promise<PromptImage | null> {
  const clipboard = clipboardService()
  if (!clipboard) return null
  try {
    const result = await clipboard.read({ preferredTypes: CLIPBOARD_TYPES })
    if (result.status !== "read") return null
    const mime = result.representation.mimeType.split(";", 1)[0]?.trim().toLowerCase() ?? ""
    const bytes = Buffer.from(result.representation.bytes)
    if (mime.startsWith("image/")) {
      return {
        id: `img_${Date.now()}`,
        mime,
        data: bytes.toString("base64"),
        name: "pasted image",
      }
    }
    return imageFromText(bytes.toString("utf8"))
  } catch {
    return null
  }
}

async function readClipboardImage(): Promise<PromptImage | null> {
  const native = await readNativeClipboardImage()
  if (native) return native
  if (process.platform === "win32") return readWindowsClipboardImage("powershell")
  if (process.platform === "linux" && (process.env.WSL_DISTRO_NAME || process.env.WSL_INTEROP)) {
    return readWindowsClipboardImage("powershell.exe")
  }
  return null
}

function readWindowsClipboardImage(command: string): Promise<PromptImage | null> {
  const script =
    "Add-Type -AssemblyName System.Windows.Forms; " +
    "Add-Type -AssemblyName System.Drawing; " +
    "$name = 'clipboard.png'; $mime = 'image/png'; $data = $null; " +
    "if ([Windows.Forms.Clipboard]::ContainsFileDropList()) { " +
    "$file = [Windows.Forms.Clipboard]::GetFileDropList() | Select-Object -First 1; " +
    "if ($file -and (Test-Path $file)) { " +
    "$ext = [IO.Path]::GetExtension($file).ToLower(); " +
    "$map = @{'.png'='image/png';'.jpg'='image/jpeg';'.jpeg'='image/jpeg';'.webp'='image/webp';'.gif'='image/gif';'.bmp'='image/bmp'}; " +
    "if ($map.ContainsKey($ext)) { $mime = $map[$ext]; $name = [IO.Path]::GetFileName($file); $data = [Convert]::ToBase64String([IO.File]::ReadAllBytes($file)) } } }; " +
    "if (-not $data -and [Windows.Forms.Clipboard]::ContainsImage()) { " +
    "$img = [Windows.Forms.Clipboard]::GetImage(); $ms = New-Object System.IO.MemoryStream; " +
    "$img.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png); $data = [Convert]::ToBase64String($ms.ToArray()) }; " +
    "if ($data) { @{ name = $name; mime = $mime; data = $data } | ConvertTo-Json -Compress }"
  return new Promise((resolve) => {
    execFile(
      command,
      ["-NoProfile", "-STA", "-Command", script],
      { encoding: "utf8", timeout: 5000, maxBuffer: 16 * 1024 * 1024 },
      (error, stdout) => {
        const raw = stdout?.trim() ?? ""
        if (error || !raw) {
          resolve(null)
          return
        }
        try {
          const parsed = JSON.parse(raw) as { name?: string; mime?: string; data?: string }
          if (!parsed.data) {
            resolve(null)
            return
          }
          resolve({
            id: `img_${Date.now()}`,
            mime: parsed.mime ?? "image/png",
            data: parsed.data,
            name: parsed.name ?? "clipboard.png",
          })
        } catch {
          resolve(null)
        }
      },
    )
  })
}
