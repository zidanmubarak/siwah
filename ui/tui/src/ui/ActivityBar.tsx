import { createEffect, createMemo, createSignal, onCleanup, Show } from "solid-js"
import { backgroundWorkSummary } from "../backgroundActivity"
import { formatBinding } from "../commands"
import { clipCells, toolCallSummary } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import { Spark } from "./Motion"
import { advanceRunClock, elapsedLabel, type RunClock } from "./spark"
import { ledgerShellPreview } from "./terminalTool"

/** One activity line; no repeated spinner rows in the streaming transcript. */
export function ActivityBar(props: {
  gate?: boolean
  away: boolean
  position: number
  jumpKey: string
  cancelKey: string
  onJump: () => void
}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const [elapsed, setElapsed] = createSignal("")
  let clock: RunClock | null = null
  createEffect(() => {
    clock = advanceRunClock(
      clock,
      store.running(),
      store.session()?.id ?? "",
      store.activeRunId(),
      performance.now(),
    )
    const current = clock
    if (!current) {
      setElapsed("")
      return
    }
    const tick = () => setElapsed(elapsedLabel(current.started, performance.now()))
    tick()
    const timer = setInterval(tick, 1000)
    onCleanup(() => clearInterval(timer))
  })

  const background = createMemo(() =>
    backgroundWorkSummary(store.messages(), store.backgroundActors()),
  )
  const kind = () => {
    if (store.cancelling()) return "cancel"
    if (store.permission()) return "permission"
    if (store.question()) return "question"
    if (!store.running()) return background() ? "background" : "idle"
    if (store.providerRetry()) return "retry"
    return "active"
  }
  const warning = () => ["permission", "question", "retry"].includes(kind())
  const tone = () => (warning() ? theme.warning : kind() === "cancel" ? theme.muted : theme.accent)
  const marker = () => {
    if (kind() === "permission") return "!"
    if (kind() === "question") return "?"
    if (kind() === "retry") return "↻"
    return "◌"
  }
  const withBackground = (line: string) => {
    const work = background()
    return work ? `${line} · ${work.label}` : line
  }
  const activity = createMemo(() => {
    switch (kind()) {
      case "cancel":
        return "cancelling run…"
      case "permission":
        return props.gate ? "" : "permission required"
      case "question":
        return props.gate ? "" : "waiting for your answer"
      case "idle":
        return ""
      case "background":
        return background()?.label ?? ""
      case "retry": {
        const retry = store.providerRetry()
        if (!retry) return "retrying provider"
        const delay = (retry.delayMs / 1000).toFixed(1)
        const count = retry.max > 0 ? `${retry.attempt}/${retry.max}` : `${retry.attempt}`
        if (dimensions().width < 80) return `retry ${count} · ${delay}s`
        return `retrying in ${delay}s · attempt ${count} · ${retry.code.replace(/_/g, " ")}`
      }
    }
    const phase = store.runPhase()
    if (phase) return withBackground(phase.label)
    const messages = store.messages()
    let index = messages.length - 1
    while (index >= 0 && messages[index].role !== "assistant") index -= 1
    const active = messages[index]
    const tools = active?.toolCalls.filter((tool) => tool.status === "running") ?? []
    if (tools.length > 0) {
      const first = tools[0]
      const more = tools.length > 1 ? ` +${tools.length - 1}` : ""
      const command = toolCallSummary("bash", first?.summary ?? "").replace(/^\$\s*/, "")
      const detail =
        first?.name === "bash" && command
          ? ledgerShellPreview(command.split(/\r?\n/, 1)[0]?.trim() ?? "", store.session()?.cwd)
          : ""
      return withBackground(
        `running ${first?.name ?? "tool"}${more}${detail ? ` · ${detail}` : ""}`,
      )
    }
    if (active?.streaming && active.content) return withBackground("writing response")
    if (active?.streaming && active.reasoning) return withBackground("thinking")
    return withBackground("waiting for model")
  })
  const shortcut = () => {
    if (props.away) {
      const progress = `${Math.max(1, Math.min(99, props.position))}%`
      const notice = store.runNotice()
      const base =
        dimensions().width < 60
          ? `↓ ${progress}`
          : `↓ latest · ${progress} · ${formatBinding(props.jumpKey)}`
      if (notice) return `${base} · ${notice.tone === "error" ? "×" : "!"} ${notice.title}`
      return base
    }
    if (kind() === "cancel" || props.gate) return ""
    if (kind() === "question") return `${formatBinding(props.cancelKey)} dismiss`
    return store.running() ? `${formatBinding(props.cancelKey)} cancel` : ""
  }
  const available = () => Math.max(0, dimensions().width - 4)
  const rightLabel = () =>
    clipCells(shortcut(), Math.floor(available() * (activity() ? 0.35 : 0.7)))
  const timeLabel = () =>
    kind() === "active" && dimensions().width >= 55 && elapsed() ? `· ${elapsed()}` : ""
  const activityWidth = () => {
    const reserved = [rightLabel(), timeLabel()]
      .filter(Boolean)
      .reduce((width, label) => width + Bun.stringWidth(label) + 1, 0)
    return Math.max(0, available() - reserved - (activity() ? 2 : 0))
  }
  return (
    <box
      id="activity-bar"
      flexDirection="row"
      width="100%"
      visible={Boolean(activity() || rightLabel())}
      height={activity() || rightLabel() ? 1 : 0}
      flexShrink={0}
      paddingX={2}
      gap={1}
    >
      <Show when={activity()}>
        <Show
          when={kind() === "active"}
          fallback={
            <text fg={tone()} width={1} height={1} flexShrink={0} wrapMode="none">
              {marker()}
            </text>
          }
        >
          <Spark active={kind() === "active"} color={theme.accent} />
        </Show>
      </Show>
      <box flexDirection="row" flexGrow={1} flexBasis={0} minWidth={0} gap={1}>
        <Show when={activity()}>
          <text fg={tone()} wrapMode="none" flexShrink={1} minWidth={0}>
            {clipCells(activity(), activityWidth())}
          </text>
        </Show>
        <Show when={timeLabel()}>
          <text fg={theme.dim} wrapMode="none" flexShrink={0}>
            {timeLabel()}
          </text>
        </Show>
      </box>
      <Show when={rightLabel()}>
        <text
          fg={props.away ? theme.accent : theme.dim}
          wrapMode="none"
          flexShrink={0}
          onMouseDown={() => {
            if (props.away) props.onJump()
          }}
        >
          {rightLabel()}
        </text>
      </Show>
    </box>
  )
}
