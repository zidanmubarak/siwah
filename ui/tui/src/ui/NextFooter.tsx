import { Show } from "solid-js"
import { clipCells, gitBranch, projectName } from "../util"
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
  const session = () => store.session()
  const cwd = () => session()?.cwd ?? process.env.SIWAH_WORKSPACE ?? process.cwd()
  const branch = () => {
    const value = gitBranch(cwd())
    return value === "no-git" ? "" : value
  }
  const mode = () => store.currentMode()
  const permission = () => store.permissionMode()
  const context = () => store.contextSummary()
  const usage = () => store.usageSummary()
  const right = () => [projectName(cwd()), branch()].filter(Boolean).join("  ")
  return (
    <box
      flexDirection="column"
      width="100%"
      height={props.composerIdentity ? 1 : 2}
      paddingX={2}
      flexShrink={0}
    >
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
      <box flexDirection="row" justifyContent="space-between" width="100%" height={1} gap={1}>
        <text fg={theme.dim} wrapMode="none" minWidth={0}>
          {props.composerIdentity ? `${context()} · ${usage()}` : usage()}
        </text>
        {dimensions().width >= 70 ? (
          <text fg={theme.dim} wrapMode="none" flexShrink={1}>
            {clipCells(
              [right(), props.composerIdentity ? "" : "enter send · ctrl+p"]
                .filter(Boolean)
                .join("  ·  "),
              Math.max(18, Math.floor(dimensions().width * 0.58)),
              true,
            )}
          </text>
        ) : null}
      </box>
    </box>
  )
}
