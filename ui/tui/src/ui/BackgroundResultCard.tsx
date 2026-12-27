import type { BoxRenderable, MouseEvent } from "@opentui/core"
import { TextAttributes } from "@opentui/core"
import { createMemo, createSignal, Show } from "solid-js"
import { ACTOR_REPORT_LIMIT, type ActorEvent } from "../actorEvents"
import { sanitizeTerminalText } from "../terminalText"
import type { Theme } from "../theme"
import { clipCells, lineCount } from "../util"
import { ActorTimeline } from "./ActorTimeline"
import { useDimensions, useStore, useTheme } from "./context"
import { MarkdownText } from "./MarkdownText"

const REPORT_PREVIEW_LINES = 10
const REPORT_PREVIEW_CHARS = 1200

function reportPreview(content: string): string {
  let lines = content.split("\n").slice(0, REPORT_PREVIEW_LINES)
  const fences: number[] = []
  lines.forEach((line, index) => {
    if (/^\s*```/.test(line)) fences.push(index)
  })
  if (fences.length % 2 === 1) {
    const open = fences[fences.length - 1] ?? -1
    if (open > 0) lines = lines.slice(0, open)
  }
  let preview = lines.join("\n")
  if (preview.length > REPORT_PREVIEW_CHARS) {
    preview = `${preview.slice(0, REPORT_PREVIEW_CHARS - 1).trimEnd()}…`
  }
  if (lines.length === 1 && /^\s*```/.test(lines[0] ?? "")) preview = lines[0] ?? ""
  return preview
}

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

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`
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
  const [reportOpen, setReportOpen] = createSignal(false)
  const [measuredWidth, setMeasuredWidth] = createSignal(0)
  let root: BoxRenderable | undefined
  let activityDown: { x: number; y: number } | null = null
  let transcriptDown: { x: number; y: number } | null = null
  let reportDown: { x: number; y: number } | null = null
  const isClick = (down: { x: number; y: number } | null, event: MouseEvent): boolean => {
    if (!down || event.button !== 0) return false
    return Math.abs(event.x - down.x) <= 1 && Math.abs(event.y - down.y) <= 1
  }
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
  const toolCount = () => events().filter((event) => event.kind === "tool").length
  const cardWidth = () => measuredWidth() || Math.max(1, dimensions().width - 4)
  const contentWidth = () => Math.max(1, cardWidth() - 5)
  const timelineWidth = () => contentWidth()
  const reportLines = () => lineCount(body())
  const longReport = () =>
    reportLines() > REPORT_PREVIEW_LINES || body().length > REPORT_PREVIEW_CHARS
  const previewBody = () => reportPreview(body())
  const meta = () => {
    const parts: string[] = []
    if (actorId()) parts.push(actorId())
    if (hasEvents()) {
      parts.push(plural(events().length, "event", "events"))
      if (toolCount() > 0) parts.push(plural(toolCount(), "tool", "tools"))
    }
    return clipCells(parts.join(" · "), contentWidth())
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
      <Show when={meta()}>
        <text fg={theme.dim} wrapMode="none">
          {meta()}
        </text>
      </Show>
      <Show when={body().trim().length > 0 || error()}>
        <box flexDirection="column" marginTop={1} minWidth={0}>
          <Show when={body().trim().length > 0}>
            <box flexDirection="column" width="100%" minWidth={0}>
              <Show
                when={!longReport() || reportOpen()}
                fallback={<MarkdownText content={previewBody()} streaming={false} />}
              >
                <MarkdownText content={body()} streaming={false} />
              </Show>
              <Show when={longReport()}>
                <box
                  id={`background-report-toggle-${actorId() || "card"}`}
                  flexShrink={0}
                  minWidth={0}
                  onMouseDown={(event: MouseEvent) => {
                    event.stopPropagation()
                    reportDown = event.button === 0 ? { x: event.x, y: event.y } : null
                  }}
                  onMouseUp={(event: MouseEvent) => {
                    event.stopPropagation()
                    if (isClick(reportDown, event)) setReportOpen((open) => !open)
                    reportDown = null
                  }}
                >
                  <text fg={theme.accent} wrapMode="none">
                    {reportOpen()
                      ? `▾ Collapse report · ${plural(reportLines(), "line", "lines")}`
                      : `▸ Show full report · ${plural(reportLines(), "line", "lines")}`}
                  </text>
                </box>
              </Show>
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
      <Show when={(isSubagent() && Boolean(actorId())) || hasEvents()}>
        <box flexDirection="row" gap={2} marginTop={1} minWidth={0} flexShrink={0}>
          <Show when={isSubagent() && Boolean(actorId())}>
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
                if (isClick(transcriptDown, event)) openTranscript()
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
              flexShrink={0}
              minWidth={0}
              onMouseDown={(event: MouseEvent) => {
                event.stopPropagation()
                activityDown = event.button === 0 ? { x: event.x, y: event.y } : null
              }}
              onMouseUp={(event: MouseEvent) => {
                event.stopPropagation()
                if (isClick(activityDown, event)) setActivityOpen((open) => !open)
                activityDown = null
              }}
            >
              <text fg={theme.muted} wrapMode="none">
                {activityOpen() ? "▾ activity" : "▸ activity"}
              </text>
            </box>
          </Show>
        </box>
      </Show>
      <Show when={activityOpen() && hasEvents()}>
        <box flexDirection="column" marginTop={1} minWidth={0} flexShrink={0}>
          <ActorTimeline events={events()} width={timelineWidth()} />
        </box>
      </Show>
    </box>
  )
}
