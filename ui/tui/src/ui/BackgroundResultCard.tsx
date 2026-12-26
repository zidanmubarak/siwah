import type { BoxRenderable, MouseEvent } from "@opentui/core"
import { TextAttributes } from "@opentui/core"
import { createMemo, createSignal, Show } from "solid-js"
import { ACTOR_REPORT_LIMIT, type ActorEvent } from "../actorEvents"
import { sanitizeTerminalText } from "../terminalText"
import type { Theme } from "../theme"
import { ActorTimeline } from "./ActorTimeline"
import { useDimensions, useStore, useTheme } from "./context"
import { MarkdownText } from "./MarkdownText"

function statusColor(theme: Theme, status: string): string | undefined {
  switch (status) {
    case "completed":
    case "ok":
    case "done":
    case "finished":
      return theme.success
    case "error":
    case "failed":
      return theme.error
    case "cancelled":
    case "canceled":
    case "killed":
      return theme.warning
    case "running":
      return theme.accent
    default:
      return theme.muted
  }
}

/** Readable card for a finished (or failed) background subagent or shell job. */
export function BackgroundResultCard(props: {
  kind: string
  status: string
  title: string
  actorId?: string
  text: string
  textTruncated?: boolean
  error?: string
  events?: ActorEvent[]
}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const [activityOpen, setActivityOpen] = createSignal(false)
  const [measuredWidth, setMeasuredWidth] = createSignal(0)
  let root: BoxRenderable | undefined
  let down: { x: number; y: number } | null = null
  let transcriptDown: { x: number; y: number } | null = null
  const kind = createMemo(() => sanitizeTerminalText(props.kind).trim())
  const status = createMemo(() => sanitizeTerminalText(props.status).trim())
  const title = createMemo(() => sanitizeTerminalText(props.title).trim())
  const actorId = createMemo(() => sanitizeTerminalText(props.actorId ?? "").trim())
  const rawBody = createMemo(() => sanitizeTerminalText(props.text))
  const body = createMemo(() => rawBody().slice(0, ACTOR_REPORT_LIMIT))
  const truncated = () => props.textTruncated === true || rawBody().length > ACTOR_REPORT_LIMIT
  const isSubagent = () => kind().toLowerCase() === "subagent"
  const openTranscript = () => {
    if (!isSubagent() || !actorId()) return
    store.openDialog({
      type: "actor-transcript",
      sessionId: actorId(),
      title: title(),
      status: status(),
    })
  }
  const error = createMemo(() => sanitizeTerminalText(props.error ?? "").trim())
  const events = () => props.events ?? []
  const hasEvents = () => events().length > 0
  const timelineWidth = () => {
    const cardWidth = measuredWidth() || Math.max(1, dimensions().width - 4)
    return Math.max(1, cardWidth - 5)
  }
  const tone = createMemo(() => statusColor(theme, status()))
  return (
    <box
      ref={(node) => {
        root = node
      }}
      onSizeChange={() => {
        if (root) setMeasuredWidth(root.width)
      }}
      flexDirection="column"
      width="100%"
      minWidth={0}
      flexShrink={0}
      border={["left"]}
      borderColor={tone()}
      paddingX={2}
    >
      <box flexDirection="row" gap={1} minWidth={0} flexShrink={0}>
        <Show when={kind()}>
          <text fg={theme.muted} bg={theme.panelAlt} wrapMode="none" flexShrink={0}>
            {` ${kind()} `}
          </text>
        </Show>
        <Show when={status()}>
          <text
            fg={tone()}
            bg={theme.panelAlt}
            attributes={TextAttributes.BOLD}
            wrapMode="none"
            flexShrink={0}
          >
            {` ${status()} `}
          </text>
        </Show>
        <Show when={title()}>
          <text
            fg={theme.text}
            attributes={TextAttributes.BOLD}
            wrapMode="word"
            flexShrink={1}
            minWidth={0}
          >
            {title()}
          </text>
        </Show>
      </box>
      <Show when={actorId()}>
        <text fg={theme.dim} wrapMode="none">
          {actorId()}
        </text>
      </Show>
      <Show when={body().trim().length > 0 || error()}>
        <box flexDirection="column" marginTop={1} minWidth={0}>
          <Show when={body().trim().length > 0}>
            <box flexDirection="column" width="100%" minWidth={0}>
              <MarkdownText content={body()} streaming={false} />
            </box>
          </Show>
          <Show when={error()}>
            <text fg={theme.error} wrapMode="word">
              {`Error: ${error()}`}
            </text>
          </Show>
          <Show when={truncated()}>
            <text fg={theme.warning} wrapMode="word">
              {isSubagent()
                ? "report truncated · open full transcript for the complete report"
                : "report truncated"}
            </text>
          </Show>
        </box>
      </Show>
      <Show when={isSubagent() && actorId()}>
        <box
          id={`background-transcript-open-${actorId()}`}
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
      <Show when={hasEvents()}>
        <box
          id={`background-activity-toggle-${actorId() || "card"}`}
          flexDirection="row"
          marginTop={1}
          minWidth={0}
          flexShrink={0}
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
              setActivityOpen((open) => !open)
            }
            down = null
          }}
        >
          <text fg={theme.muted} wrapMode="none" flexShrink={0}>
            {`${activityOpen() ? "▾" : "▸"} activity · ${events().length} events`}
          </text>
        </box>
        <Show when={activityOpen()}>
          <box flexDirection="column" marginTop={1} minWidth={0} flexShrink={0}>
            <ActorTimeline events={events()} width={timelineWidth()} />
          </box>
        </Show>
      </Show>
    </box>
  )
}
