import { createMemo, For, Show } from "solid-js"
import { clipCells, formatTokens, gitBranch, projectName } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import { contextPulse } from "./pulse"

/** Zen Pulse is shared by classic and next when Monolith owns the composer identity. */
export function PulseFooter(props: { classic?: boolean; layoutWidth?: number } = {}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const cells = (value: string) => Bun.stringWidth(value)
  const width = () => Math.max(1, (props.layoutWidth ?? dimensions().width) - 4)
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
  const effort = () => `effort ${store.effort() ?? "auto"}`
  const usage = () => `session ${store.usageSummary()}`
  const cwd = () => store.session()?.cwd ?? process.env.SIWAH_WORKSPACE ?? process.cwd()
  const branch = createMemo(() => {
    const value = gitBranch(cwd())
    return value === "no-git" ? "" : value
  })
  const workspace = () => [projectName(cwd()), branch()].filter(Boolean).join(" · ")

  // Cell budgets account for all explicit gaps. On narrow terminals, move session
  // usage and workspace to a second row instead of hiding the context percentage.
  const basicWidth = () => cells(`ctx ${filled()}${empty()} ${reading().label}`)
  const showEffort = () => width() >= basicWidth() + 3 + cells(effort())
  const effortWidth = () => (showEffort() ? 3 + cells(effort()) : 0)
  const showSize = () =>
    Boolean(size()) && width() >= basicWidth() + 1 + cells(size()) + effortWidth()
  const primaryWidth = () => basicWidth() + (showSize() ? 1 + cells(size()) : 0) + effortWidth()
  const usageInline = () => width() >= primaryWidth() + 3 + cells(usage()) + 9
  const firstWidth = () => primaryWidth() + (usageInline() ? 3 + cells(usage()) : 0)
  const workspaceBudget = () => Math.max(0, width() - firstWidth() - 1)
  const secondUsage = () => clipCells(usage(), Math.max(1, width() - (workspace() ? 9 : 0)))
  const secondWorkspace = () =>
    clipCells(workspace(), Math.max(0, width() - cells(secondUsage()) - 1), true)

  type Notice = { label: string; color: string; action?: () => void }
  const notices = createMemo(() => {
    const items: Notice[] = []
    const connection = store.connection()
    if (connection !== "online") {
      items.push({
        label:
          connection === "connecting" || connection === "reconnecting" ? connection : "offline",
        color:
          connection === "connecting" || connection === "reconnecting"
            ? theme.warning
            : theme.error,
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
    if (props.classic) {
      if (store.usingChatGPTPlan()) {
        items.push({
          label: "ChatGPT plan",
          color: theme.accent,
          action: () => store.openDialog({ type: "cost" }),
        })
      }
      const evolution = store.evolution()
      if (dimensions().width >= 120 && evolution?.tag) {
        items.push({ label: `${evolution.tag} ${evolution.status ?? "idle"}`, color: theme.dim })
      }
    }
    // Keep critical notices first; clip only the final item if space is tight.
    let remaining = width()
    const visible: Notice[] = []
    for (const item of items) {
      const room = remaining - (visible.length > 0 ? 3 : 0)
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
          <Show when={usageInline()}>
            <text fg={theme.dim} wrapMode="none" flexShrink={0}>
              {"·"}
            </text>
            <text fg={theme.muted} wrapMode="none" flexShrink={0}>
              {usage()}
            </text>
          </Show>
        </box>
        <Show when={usageInline() && workspaceBudget() > 0}>
          <text fg={theme.muted} wrapMode="none" flexShrink={0}>
            {clipCells(workspace(), workspaceBudget(), true)}
          </text>
        </Show>
      </box>
      <Show when={!usageInline()}>
        <box flexDirection="row" justifyContent="space-between" width="100%" height={1} gap={1}>
          <text fg={theme.muted} wrapMode="none" minWidth={0}>
            {secondUsage()}
          </text>
          <Show when={secondWorkspace()}>
            <text fg={theme.muted} wrapMode="none" flexShrink={0}>
              {secondWorkspace()}
            </text>
          </Show>
        </box>
      </Show>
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
