import type { MouseEvent } from "@opentui/core"
import { createSignal, Index, Show } from "solid-js"
import { actorText } from "../actorActivity"
import type { ActorEvent } from "../actorEvents"
import { clipCells } from "../util"
import { ActorTimeline, actorTerminalStatus } from "./ActorTimeline"
import { useStore, useTheme } from "./context"
import { terminalStatus } from "./terminalTool"

export function ActorDetail(props: {
  id: string
  label: string
  status: string
  activity?: string
  detail?: string
  width: number
  sessionId?: string
  transcriptTitle?: string
  events?: ActorEvent[]
  reportText?: string
  reportTruncated?: boolean
  error?: string
}) {
  const store = useStore()
  const theme = useTheme()
  const [open, setOpen] = createSignal(false)
  let down: { x: number; y: number } | null = null
  let transcriptDown: { x: number; y: number } | null = null
  const openTranscript = () => {
    if (!props.sessionId) return
    store.openDialog({
      type: "actor-transcript",
      sessionId: props.sessionId,
      title: props.transcriptTitle ?? props.label,
      status: props.status,
    })
  }
  const color = () => {
    if (props.status === "running") return theme.accent
    if (props.status === "error" || props.status === "failed") return theme.error
    if (props.status === "cancelled" || props.status === "killed") return theme.warning
    return theme.success
  }
  const glyph = () => terminalStatus(actorTerminalStatus(props.status)).symbol
  const headerWidth = () => Math.max(1, props.width - 2)
  const detailWidth = () => Math.max(1, props.width - 3)
  const activityText = () => {
    const value = actorText(props.activity)
      .replace(/[\n\t]/g, " ")
      .trim()
    if (!value) return ""
    return clipCells(value, Math.max(4, Math.min(24, headerWidth() - 26)))
  }
  const labelBudget = () =>
    Math.max(0, headerWidth() - (activityText() ? 7 + Bun.stringWidth(activityText()) : 4))
  const labelText = () => clipCells(actorText(props.label).replace(/[\n\t]/g, " "), labelBudget())
  const events = () => props.events ?? []
  const hasEvents = () => events().length > 0
  const counts = () => {
    let tools = 0
    for (const event of events()) {
      if (event.kind === "tool") tools += 1
    }
    return { events: events().length, tools }
  }
  const summary = () => {
    if (!hasEvents()) {
      return props.status === "running" ? "live activity · recent output" : "recent activity"
    }
    const { events: total, tools } = counts()
    const parts = [`${total} ${total === 1 ? "event" : "events"}`]
    if (tools > 0) parts.push(`${tools} ${tools === 1 ? "tool" : "tools"}`)
    return `${props.status === "running" ? "live activity" : "activity"} · ${parts.join(" · ")}`
  }
  const lines = () => {
    const cleaned = actorText(props.detail)
      .split("\n")
      .map((line) => line.trimEnd())
      .join("\n")
    const output = (cleaned.trimEnd() || "No detailed events received yet.").split("\n")
    return output.length > 200 ? ["[earlier lines omitted]", ...output.slice(-200)] : output
  }
  return (
    <box
      flexDirection="column"
      marginLeft={4}
      border={["left"]}
      borderColor={open() ? color() : theme.border}
      minWidth={0}
      flexShrink={0}
    >
      <box
        id={`actor-header-${props.id}`}
        flexDirection="row"
        paddingLeft={1}
        height={1}
        flexShrink={0}
        gap={1}
        minWidth={0}
        onMouseDown={(event: MouseEvent) => {
          event.stopPropagation()
          down = event.button === 0 ? { x: event.x, y: event.y } : null
        }}
        onMouseUp={(event: MouseEvent) => {
          event.stopPropagation()
          if (
            down &&
            event.button === 0 &&
            Math.abs(event.x - down.x) <= 1 &&
            Math.abs(event.y - down.y) <= 1
          ) {
            setOpen((value) => !value)
          }
          down = null
        }}
      >
        <text fg={color()} width={1} flexShrink={0} wrapMode="none">
          {Bun.stringWidth(glyph()) === 1 ? glyph() : "●"}
        </text>
        <text fg={theme.dim} width={1} flexShrink={0} wrapMode="none">
          {open() ? "▾" : "▸"}
        </text>
        <text
          fg={open() ? theme.text : theme.muted}
          wrapMode="none"
          flexGrow={1}
          flexShrink={1}
          minWidth={0}
        >
          {labelText()}
        </text>
        <Show when={activityText()}>
          <text fg={theme.muted} bg={theme.panelAlt} wrapMode="none" flexShrink={0}>
            {` ${activityText()} `}
          </text>
        </Show>
      </box>
      <Show when={open()}>
        <box
          id={`actor-detail-${props.id}`}
          flexDirection="column"
          paddingX={1}
          backgroundColor={theme.panel}
          minWidth={0}
          flexShrink={0}
        >
          <box flexDirection="row" gap={2} minWidth={0} flexShrink={0}>
            <text fg={theme.dim} wrapMode="none" flexGrow={1} flexShrink={1} minWidth={0}>
              {summary()}
            </text>
            <Show when={props.sessionId}>
              <box
                id={`actor-transcript-open-${props.id}`}
                flexShrink={0}
                minWidth={0}
                onMouseDown={(event: MouseEvent) => {
                  event.stopPropagation()
                  transcriptDown = event.button === 0 ? { x: event.x, y: event.y } : null
                }}
                onMouseUp={(event: MouseEvent) => {
                  event.stopPropagation()
                  if (
                    transcriptDown &&
                    event.button === 0 &&
                    Math.abs(event.x - transcriptDown.x) <= 1 &&
                    Math.abs(event.y - transcriptDown.y) <= 1
                  ) {
                    openTranscript()
                  }
                  transcriptDown = null
                }}
              >
                <text fg={theme.accent} wrapMode="none">
                  {"▸ open full transcript"}
                </text>
              </box>
            </Show>
          </box>
          <Show
            when={hasEvents()}
            fallback={
              <Index each={lines()}>
                {(line) => (
                  <text fg={theme.text} width="100%" minWidth={0} flexShrink={0} wrapMode="word">
                    {line() || " "}
                  </text>
                )}
              </Index>
            }
          >
            <ActorTimeline
              events={events()}
              width={detailWidth()}
              legacyText={props.detail}
              reportText={props.reportText}
              reportTruncated={props.reportTruncated}
              error={props.error}
            />
          </Show>
        </box>
      </Show>
    </box>
  )
}
