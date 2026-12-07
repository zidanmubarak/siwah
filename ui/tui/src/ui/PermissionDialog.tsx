import { TextAttributes } from "@opentui/core"
import { useKeyboard, usePaste } from "@opentui/solid"
import { createEffect, createSignal, For, Show } from "solid-js"
import type { PermissionChoice } from "../api/client"
import { bindingMatches } from "../commands"
import { clipCells, clipLines } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import { gateChoiceLabel, gateGeometry } from "./gate"

export function PermissionDialog(props: { cancelKey: string }) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const geometry = () => gateGeometry(dimensions().width, dimensions().height)
  const permission = () => store.permission()
  const available = () => Boolean(permission()) && !store.dialog() && !store.cancelling()
  const [denying, setDenying] = createSignal(false)
  const [reason, setReason] = createSignal("")
  createEffect(() => {
    permission()?.requestId
    setDenying(false)
    setReason("")
  })
  const choose = (decision: PermissionChoice) => {
    if (!available() || !permission()?.choices.includes(decision)) return
    if (decision === "deny") setDenying(true)
    else void store.resolvePermission(decision)
  }
  usePaste((event) => {
    if (!available() || !denying()) return
    event.preventDefault()
    event.stopPropagation()
    if (event.metadata?.kind !== "binary") {
      setReason((value) => value + new TextDecoder().decode(event.bytes).replace(/[\r\n]/g, " "))
    }
  })
  useKeyboard((key) => {
    if (!available()) return
    if (store.running() && bindingMatches(key, props.cancelKey)) return
    // A modified shortcut is never an approval alias (Ctrl+O is tool output).
    if (key.ctrl || key.meta || (key.shift && !denying())) return
    const name = key.name.toLowerCase()
    if (denying()) {
      key.stopPropagation()
      if (name === "escape") setDenying(false)
      else if (name === "return")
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
    if (name === "escape") {
      key.stopPropagation()
      if (permission()?.choices.includes("deny"))
        void store.resolvePermission("deny", "Denied by user")
    } else if (choice) {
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
                  request().tool,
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
          <box
            backgroundColor={theme.panelAlt}
            paddingX={1}
            marginY={dimensions().height >= 28 ? 1 : 0}
            maxHeight={geometry().previewRows}
          >
            <text fg={theme.text} wrapMode="word">
              {clipLines(request().preview, geometry().previewRows)}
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
            <text fg={theme.dim}>
              {store.running() && props.cancelKey === "escape"
                ? "Enter deny · Esc cancel run"
                : "Enter deny · Esc back"}
            </text>
          </Show>
          <Show when={!denying()}>
            <text fg={theme.dim} wrapMode="word">
              {`${request().choices.includes("once") ? "Enter allow once · " : ""}${store.running() ? `${props.cancelKey} cancel run` : request().choices.includes("deny") ? "Esc deny" : "Waiting for your approval"}`}
            </text>
          </Show>
        </box>
      )}
    </Show>
  )
}
