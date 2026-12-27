import { createMemo, For, Show } from "solid-js"
import type { ThemeColor } from "../theme"
import { clipCells, formatTokens, gitBranch, gitDirty, projectName } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import { contextPulse } from "./pulse"
import { nextShellWidth } from "./shellLayout"

/** Cells used by ` · ` between adjacent compact footer fields (gap + dot + gap). */
export const FOOTER_GAP = 3

export function footerWidth(columns: number, paddingX = 2): number {
  return Math.max(1, columns - paddingX * 2)
}

export function footerFieldsWidth(fields: string[]): number {
  if (fields.length === 0) return 0
  return (
    fields.reduce((total, field) => total + Bun.stringWidth(field), 0) +
    (fields.length - 1) * FOOTER_GAP
  )
}

export function connectionLabel(connection: string): string {
  if (connection === "online") return ""
  if (connection === "connecting" || connection === "reconnecting") return connection
  return "offline"
}

export function effortLabel(effort: string | null | undefined): string {
  return `effort ${effort ?? "auto"}`
}

/** Reserve required fields, then add optional fields in order while they still fit. */
export function fitFooterFields<T extends { text: string }>(
  width: number,
  required: string[],
  optional: T[],
): { optional: T[]; remaining: number } {
  let used = footerFieldsWidth(required)
  const chosen: T[] = []
  for (const item of optional) {
    const next = used + (used > 0 ? FOOTER_GAP : 0) + Bun.stringWidth(item.text)
    if (next > width) continue
    chosen.push(item)
    used = next
  }
  return { optional: chosen, remaining: Math.max(0, width - used) }
}

/** Zen Pulse is shared by classic and next when Monolith owns the composer identity. */
export function PulseFooter(
  props: { classic?: boolean; layoutWidth?: number; next?: boolean } = {},
) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const cells = (value: string) => Bun.stringWidth(value)
  const width = () =>
    footerWidth(
      props.layoutWidth ??
        (props.next
          ? Math.min(dimensions().width, nextShellWidth(dimensions().width))
          : dimensions().width),
    )
  const segments = () => (width() >= 100 ? 16 : width() >= 64 ? 10 : width() >= 24 ? 5 : 3)
  const reading = createMemo(() => contextPulse(store.contextReading(), segments()))
  const tone = () => {
    switch (reading().level) {
      case "critical":
        return theme.error
      case "high":
        return theme.warning
      case "unknown":
        return theme.dim
      default:
        return theme.accent
    }
  }
  const filled = () => "█".repeat(reading().filled)
  const empty = () => "░".repeat(reading().count - reading().filled)
  const size = () => {
    const { tokens, window, estimated } = reading()
    if (tokens === null) return window === null ? "" : formatTokens(window)
    const used = `${estimated ? "~" : ""}${formatTokens(tokens)}`
    return window === null ? used : `${used}/${formatTokens(window)}`
  }
  const effort = () => effortLabel(store.effort())
  const cwd = () => store.session()?.cwd ?? process.env.SIWAH_WORKSPACE ?? process.cwd()
  const branch = createMemo(() => {
    const value = gitBranch(cwd())
    return value === "no-git" ? "" : value
  })
  const dirty = createMemo(() => (props.next && branch() ? gitDirty(cwd()) : false))
  const branchLabel = () => {
    const value = branch()
    if (!value) return ""
    return dirty() ? `${value}*` : value
  }
  const workspace = () => [projectName(cwd()), branchLabel()].filter(Boolean).join(" · ")

  // Context is primary; workspace uses remaining cells and never adds a row.
  const basicWidth = () =>
    cells(props.next ? `ctx ${reading().label}` : `ctx ${filled()}${empty()} ${reading().label}`)
  const showEffort = () => width() >= basicWidth() + 3 + cells(effort())
  const effortWidth = () => (showEffort() ? 3 + cells(effort()) : 0)
  const showSize = () =>
    Boolean(size()) && width() >= basicWidth() + 1 + cells(size()) + effortWidth()
  const primaryWidth = () => basicWidth() + (showSize() ? 1 + cells(size()) : 0) + effortWidth()
  const workspaceBudget = () => Math.max(0, width() - primaryWidth() - 1)

  type Notice = { label: string; color: ThemeColor; action?: () => void }
  const notices = createMemo(() => {
    const items: Notice[] = []
    const connection = store.connection()
    const connectionText = connectionLabel(connection)
    if (connectionText) {
      items.push({
        label: connectionText,
        color: connection === "offline" ? theme.error : theme.warning,
      })
    }
    if (reading().level === "critical") {
      items.push({
        label:
          width() < 48 && connection !== "online"
            ? "/compact ctx full"
            : "/compact context nearly full",
        color: theme.error,
      })
    } else if (reading().level === "high") {
      items.push({
        label:
          width() < 48 && connection !== "online" ? "High context usage" : "Context usage is high",
        color: theme.warning,
      })
    }
    if (store.usingChatGPTPlan()) {
      items.push({
        label: "ChatGPT plan",
        color: theme.accent,
        action: () => store.openDialog({ type: "cost" }),
      })
    }
    // Keep critical notices first; clip only the final item if space is tight.
    let remaining = width()
    const visible: Notice[] = []
    for (const item of items) {
      const room = remaining - (visible.length > 0 ? FOOTER_GAP : 0)
      if (room < 4) break
      const label = clipCells(item.label, room)
      visible.push({ ...item, label })
      remaining = room - cells(label)
    }
    return visible
  })

  return (
    <box flexDirection="column" width="100%" paddingX={2} flexShrink={0}>
      <box flexDirection="row" justifyContent="space-between" width="100%" height={1} gap={1}>
        <box flexDirection="row" gap={1} minWidth={0}>
          <text fg={theme.muted} wrapMode="none" flexShrink={0}>
            {"ctx"}
          </text>
          <Show when={!props.next}>
            <box flexDirection="row" gap={0} flexShrink={0}>
              <Show when={filled().length > 0}>
                <text fg={tone()} wrapMode="none" flexShrink={0}>
                  {filled()}
                </text>
              </Show>
              <Show when={empty().length > 0}>
                <text fg={theme.border} wrapMode="none" flexShrink={0}>
                  {empty()}
                </text>
              </Show>
            </box>
          </Show>
          <text fg={tone()} wrapMode="none" flexShrink={0}>
            {reading().label}
          </text>
          <Show when={showSize()}>
            <text fg={theme.muted} wrapMode="none" flexShrink={0}>
              {size()}
            </text>
          </Show>
          <Show when={showEffort()}>
            <text fg={theme.dim} wrapMode="none" flexShrink={0}>
              {"·"}
            </text>
            <text fg={theme.muted} wrapMode="none" minWidth={0}>
              {effort()}
            </text>
          </Show>
        </box>
        <Show when={workspace() && workspaceBudget() >= 4}>
          <text fg={theme.muted} wrapMode="none" flexShrink={0}>
            {clipCells(workspace(), workspaceBudget(), true)}
          </text>
        </Show>
      </box>
      <Show when={notices().length > 0}>
        <box flexDirection="row" width="100%" height={1} gap={1}>
          <For each={notices()}>
            {(item, index) => (
              <>
                <Show when={index() > 0}>
                  <text fg={theme.dim} wrapMode="none" flexShrink={0}>
                    {"·"}
                  </text>
                </Show>
                <text fg={item.color} wrapMode="none" flexShrink={0} onMouseDown={item.action}>
                  {item.label}
                </text>
              </>
            )}
          </For>
        </box>
      </Show>
    </box>
  )
}
