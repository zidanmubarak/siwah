import { TextAttributes } from "@opentui/core"
import { useKeyboard, usePaste } from "@opentui/solid"
import { createEffect, createSignal, For, Show } from "solid-js"
import type { PermissionChoice } from "../api/client"
import { bindingMatches, formatBinding } from "../commands"
import type { PermissionState } from "../state"
import { sanitizeTerminalText } from "../terminalText"
import { clipCells } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import { gateChoiceLabel, gateGeometry, wrappedRows } from "./gate"

function previewColumns(geometryWidth: number): number {
  return Math.max(1, geometryWidth - 2)
}

function clipLineToRows(line: string, maxRows: number, width: number): string {
  if (maxRows <= 0) return ""
  if (wrappedRows(line, width) <= maxRows) return line
  const tokens = line.split(/\s+/).filter(Boolean)
  const kept: string[] = []
  for (const token of tokens) {
    const candidate = [...kept, token].join(" ")
    if (wrappedRows(candidate, width) <= maxRows) kept.push(token)
    else break
  }
  while (kept.length > 0) {
    const candidate = `${kept.join(" ")}…`
    if (wrappedRows(candidate, width) <= maxRows) return candidate
    kept.pop()
  }
  const chars = Array.from(line).slice(0, Math.max(1, maxRows * width + 1))
  for (let end = chars.length; end > 0; end -= 1) {
    const candidate = `${chars.slice(0, end).join("")}…`
    if (wrappedRows(candidate, width) <= maxRows) return candidate
  }
  return "…"
}

function clipPreview(value: string, maxRows: number, columns: number): string {
  if (!value) return value
  if (maxRows <= 0) return ""
  const lines = value.split("\n")
  const rowWidth = Math.max(1, columns)
  if (wrappedRows(value, rowWidth) <= maxRows) return value
  const disclosure = (text: string) => clipCells(text, rowWidth)
  if (maxRows === 1) {
    if (lines.length > 1) return disclosure(`… ${lines.length - 1} more lines`)
    return clipLineToRows(lines[0] ?? "", 1, rowWidth)
  }
  const allowedRows = maxRows - 1
  const shown: string[] = []
  let usedRows = 0
  for (const line of lines) {
    const rows = wrappedRows(line, rowWidth)
    if (usedRows + rows <= allowedRows) {
      shown.push(line)
      usedRows += rows
      continue
    }
    const remaining = allowedRows - usedRows
    if (remaining > 0) {
      const clippedLine = clipLineToRows(line, remaining, rowWidth)
      if (clippedLine) {
        shown.push(clippedLine)
        usedRows += wrappedRows(clippedLine, rowWidth)
      }
    }
    break
  }
  const hiddenLines = lines.length - shown.length
  if (hiddenLines > 0) return `${shown.join("\n")}\n${disclosure(`… ${hiddenLines} more lines`)}`
  return `${shown.join("\n")}\n${disclosure("… view full with v")}`
}

function attributionLabel(request: PermissionState): string {
  const normalize = (value: string | undefined) =>
    sanitizeTerminalText(value ?? "")
      .replace(/\s+/g, " ")
      .trim()
  const subagent = normalize(request.subagent)
  if (subagent) return `from subagent ${subagent}`
  const child = normalize(request.childSessionId)
  if (child) return `from child ${child}`
  const task = normalize(request.taskCallId)
  if (task) return `from task ${task}`
  return ""
}

export function PermissionDialog(props: { cancelKey: string }) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const geometry = () => gateGeometry(dimensions().width, dimensions().height)
  const permission = () => store.permission()
  const waiting = () => store.permissionQueue().length
  const available = () => Boolean(permission()) && !store.dialog() && !store.cancelling()
  const submitting = () => store.permissionSubmitting()
  const [denying, setDenying] = createSignal(false)
  const [reason, setReason] = createSignal("")
  createEffect(() => {
    permission()?.requestId
    setDenying(false)
    setReason("")
  })
  const choose = (decision: PermissionChoice) => {
    if (!available() || submitting() || !permission()?.choices.includes(decision)) return
    if (decision === "deny") setDenying(true)
    else void store.resolvePermission(decision)
  }
  usePaste((event) => {
    if (!available() || !denying() || submitting()) return
    event.preventDefault()
    event.stopPropagation()
    if (event.metadata?.kind !== "binary") {
      setReason((value) => value + new TextDecoder().decode(event.bytes).replace(/[\r\n]/g, " "))
    }
  })
  useKeyboard((key) => {
    if (!available()) return
    if (store.running() && bindingMatches(key, props.cancelKey)) return
    if (submitting()) {
      key.stopPropagation()
      return
    }
    if (bindingMatches(key, props.cancelKey)) {
      key.stopPropagation()
      if (denying()) setDenying(false)
      else if (permission()?.choices.includes("deny"))
        void store.resolvePermission("deny", "Denied by user")
      return
    }
    // A modified shortcut is never an approval alias (Ctrl+O is tool output).
    if (key.ctrl || key.meta || (key.shift && !denying())) return
    const name = key.name.toLowerCase()
    if (denying()) {
      key.stopPropagation()
      if (name === "return")
        void store.resolvePermission("deny", reason().trim() || "Denied by user")
      else if (name === "backspace" || name === "delete")
        setReason((value) => Array.from(value).slice(0, -1).join(""))
      else if (
        key.sequence &&
        !key.sequence.startsWith("\x1b") &&
        Array.from(key.sequence).every(
          (char) => char.charCodeAt(0) >= 32 && char.charCodeAt(0) !== 127,
        )
      ) {
        setReason((value) => value + key.sequence)
      }
      return
    }
    if (name === "v") {
      key.stopPropagation()
      store.openDialog({ type: "permission-preview", preview: permission()?.preview ?? "" })
      return
    }
    const choice =
      name === "return" || name === "o" || name === "1"
        ? "once"
        : name === "s" || name === "2"
          ? "session"
          : name === "a" || name === "3"
            ? "always"
            : name === "d" || name === "4"
              ? "deny"
              : null
    if (choice) {
      key.stopPropagation()
      choose(choice)
    }
  })
  const choices: { value: PermissionChoice; label: string; key: string }[] = [
    { value: "once", label: "allow once", key: "o" },
    { value: "session", label: "allow session", key: "s" },
    { value: "always", label: "always allow", key: "a" },
    { value: "deny", label: "deny + reason", key: "d" },
  ]
  const keyLabel = () => formatBinding(props.cancelKey)
  return (
    <Show when={permission()}>
      {(request) => (
        <box
          id="permission-panel"
          backgroundColor={theme.panel}
          flexDirection="column"
          flexShrink={0}
          marginX={geometry().margin}
          marginBottom={1}
          paddingX={geometry().padding}
          paddingY={dimensions().height >= 28 ? 1 : 0}
        >
          <box
            flexDirection={geometry().wideHeader ? "row" : "column"}
            gap={geometry().wideHeader ? 1 : 0}
          >
            <text fg={theme.warning} attributes={TextAttributes.BOLD} wrapMode="none">
              {clipCells("! permission required", geometry().width)}
            </text>
            <box flexDirection="row" flexGrow={1} minWidth={0} gap={1}>
              <text fg={theme.muted} flexGrow={1} minWidth={0} wrapMode="none">
                {clipCells(
                  sanitizeTerminalText(request().tool),
                  Math.max(1, geometry().width - (geometry().wideHeader ? 35 : 14)),
                )}
              </text>
              <text
                fg={theme.muted}
                flexShrink={0}
                wrapMode="none"
                onMouseDown={(event) => {
                  event.stopPropagation()
                  if (event.button === 0 && available())
                    store.openDialog({ type: "permission-preview", preview: request().preview })
                }}
              >
                {geometry().width >= 28 ? "[v] view full" : "[v] full"}
              </text>
            </box>
          </box>
          <Show when={attributionLabel(request())}>
            <text fg={theme.muted} wrapMode="none">
              {clipCells(attributionLabel(request()), geometry().width)}
            </text>
          </Show>
          <Show when={waiting() > 0}>
            <text fg={theme.dim} wrapMode="none">
              {clipCells(
                `+${waiting()} more permission ${waiting() === 1 ? "request" : "requests"} waiting`,
                geometry().width,
              )}
            </text>
          </Show>
          <box
            id="permission-preview"
            backgroundColor={theme.panelAlt}
            paddingX={1}
            marginY={dimensions().height >= 28 ? 1 : 0}
            maxHeight={geometry().previewRows}
            overflow="hidden"
          >
            <text fg={theme.text} wrapMode="word">
              {clipPreview(
                sanitizeTerminalText(request().preview),
                geometry().previewRows,
                previewColumns(geometry().width),
              )}
            </text>
          </box>
          <Show
            when={denying()}
            fallback={
              <box
                flexDirection={geometry().width < 38 ? "column" : "row"}
                flexWrap="wrap"
                gap={geometry().width < 38 ? 0 : 1}
              >
                <For each={choices.filter((choice) => request().choices.includes(choice.value))}>
                  {(choice) => (
                    <text
                      fg={
                        choice.value === "deny"
                          ? theme.error
                          : choice.value === "always"
                            ? theme.warning
                            : choice.value === "once"
                              ? theme.accent
                              : theme.text
                      }
                      bg={choice.value === "once" ? theme.selection : undefined}
                      wrapMode="none"
                      onMouseDown={(event) => {
                        event.stopPropagation()
                        if (event.button === 0) choose(choice.value)
                      }}
                    >
                      {clipCells(
                        gateChoiceLabel(choice.key, choice.label, geometry().width),
                        geometry().width,
                      )}
                    </text>
                  )}
                </For>
              </box>
            }
          >
            <box backgroundColor={theme.panelAlt} paddingX={1}>
              <text fg={theme.text} wrapMode="word">
                {`Reason: ${clipCells(reason(), Math.max(1, geometry().width - 10), true) || "(optional; type here)"}`}
              </text>
            </box>
            <Show
              when={submitting()}
              fallback={
                <text fg={theme.dim}>
                  {store.running()
                    ? `Enter deny · ${keyLabel()} cancel run`
                    : `Enter deny · ${keyLabel()} back`}
                </text>
              }
            >
              <text fg={theme.accent}>Waiting for response…</text>
            </Show>
          </Show>
          <Show when={!denying()}>
            <Show
              when={submitting()}
              fallback={
                <text fg={theme.dim} wrapMode="word">
                  {`${request().choices.includes("once") ? "Enter allow once · " : ""}${store.running() ? `${keyLabel()} cancel run` : request().choices.includes("deny") ? `${keyLabel()} deny` : "Waiting for your approval"}`}
                </text>
              }
            >
              <text fg={theme.accent}>Waiting for response…</text>
            </Show>
          </Show>
        </box>
      )}
    </Show>
  )
}
