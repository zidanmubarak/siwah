import { Show } from "solid-js"
import { clipCells } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import { PulseFooter } from "./PulseFooter"

/** Footer telemetry. Monolith already renders the model, mode and permissions. */
export function NextFooter(props: { composerIdentity?: boolean } = {}) {
  return (
    <Show when={props.composerIdentity} fallback={<LegacyNextFooter />}>
      <PulseFooter />
    </Show>
  )
}

function LegacyNextFooter(props: { composerIdentity?: boolean } = {}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const mode = () => store.currentMode()
  const permission = () => store.permissionMode()
  const context = () => store.contextSummary()
  return (
    <box flexDirection="column" width="100%" height={1} paddingX={2} flexShrink={0}>
      {props.composerIdentity ? null : (
        <box flexDirection="row" justifyContent="space-between" width="100%" height={1} gap={1}>
          <box flexDirection="row" gap={1} minWidth={0}>
            <text fg={theme.accent} wrapMode="none">
              {clipCells(store.currentModel(), dimensions().width < 100 ? 28 : 40, true)}
            </text>
            <text fg={theme.dim} wrapMode="none">
              ·
            </text>
            <text fg={theme.muted} wrapMode="none">
              {mode()}
            </text>
            <text fg={theme.dim} wrapMode="none">
              ·
            </text>
            <text fg={permission() === "yolo" ? theme.warning : theme.muted} wrapMode="none">
              {permission() === "yolo" ? "AUTO" : permission()}
            </text>
          </box>
          {dimensions().width >= 76 ? (
            <text fg={theme.dim} wrapMode="none">
              {context()}
            </text>
          ) : null}
        </box>
      )}
    </box>
  )
}
