import type { MouseEvent } from "@opentui/core"
import { createMemo, createSignal, For, Index, Match, Show, Switch } from "solid-js"
import type { ActorEvent } from "../actorEvents"
import { sanitizeTerminalText } from "../terminalText"
import { clipCells, fileType, toolCallSummary } from "../util"
import { CodeBlock, CopyControl } from "./CodeBlock"
import { useTheme } from "./context"
import { DiffView } from "./DiffView"
import { MarkdownText } from "./MarkdownText"
import {
  ledgerAction,
  ledgerColumns,
  type TerminalToolStatus,
  terminalAction,
  terminalDuration,
  terminalFileTarget,
  terminalStatus,
} from "./terminalTool"
import { dedupeToolErrorOutput, formatToolOutput, stripReadFileLineNumbers } from "./toolOutput"

const MAX_ACTOR_TOOL_LINES = 200
const MAX_ACTOR_JOB_LINES = 8
const MAX_ACTOR_LEGACY_LINES = 200

export function actorTerminalStatus(status: string): TerminalToolStatus {
  switch (status) {
    case "running":
    case "pending":
      return "running"
    case "completed":
    case "ok":
    case "done":
    case "finished":
      return "ok"
    case "error":
    case "failed":
      return "error"
    case "cancelled":
    case "canceled":
    case "killed":
      return "cancelled"
    case "skipped":
      return "skipped"
    default:
      return "ok"
  }
}

function lineLabel(count: number): string {
  return `${count} ${count === 1 ? "line" : "lines"}`
}

function eventBaseKey(event: ActorEvent, index: number): string {
  switch (event.kind) {
    case "message":
    case "tool":
    case "job":
      return `${event.kind}:${event.id}`
    case "diff":
      return `diff:${index}:${event.path}`
    case "notice":
      return `notice:${index}:${event.tone}`
  }
}

function reportMatchesMessage(report: string, events: readonly ActorEvent[]): boolean {
  return events.some((event) => {
    if (event.kind !== "message") return false
    const message = sanitizeTerminalText(event.text).trim()
    if (!message) return false
    return message === report || message.startsWith(report) || message.endsWith(report)
  })
}

function MessageEventView(props: { event: Extract<ActorEvent, { kind: "message" }> }) {
  const text = createMemo(() => sanitizeTerminalText(props.event.text))
  return (
    <box
      id={`actor-message-${props.event.id}`}
      flexDirection="column"
      width="100%"
      minWidth={0}
      flexShrink={0}
    >
      <Show when={text().length > 0 || !props.event.done}>
        <MarkdownText content={text()} streaming={!props.event.done} />
      </Show>
    </box>
  )
}

function ToolEventView(props: {
  event: Extract<ActorEvent, { kind: "tool" }>
  width: number
  expanded: boolean
  onToggle: () => void
}) {
  const theme = useTheme()
  let down: { x: number; y: number } | null = null
  const summary = createMemo(() =>
    sanitizeTerminalText(
      toolCallSummary(props.event.name, sanitizeTerminalText(props.event.summary ?? "")),
    ),
  )
  const isBash = () => props.event.name === "bash" || summary().trimStart().startsWith("$")
  const action = () => terminalAction(props.event.name, props.event.edited === true, isBash())
  const displayAction = () => ledgerAction(action(), props.event.name)
  const target = () => {
    const value = summary()
    if (action() === "$") return sanitizeTerminalText(value.replace(/^\$\s?/, ""))
    return value
  }
  const status = () => terminalStatus(props.event.status)
  const statusColor = () => theme[status().tone]
  const flatTarget = createMemo(() =>
    target()
      .replace(/[\r\n\t]+/g, " ")
      .replace(/ {2,}/g, " ")
      .trim(),
  )
  const targetMultiline = () => /[\r\n\t]/.test(target())
  const formatted = createMemo(() => formatToolOutput(props.event.output ?? ""))
  const errorText = createMemo(() => sanitizeTerminalText(props.event.error ?? "").trimEnd())
  const failure = createMemo(() => {
    if (props.event.status !== "error") {
      return { error: errorText(), output: formatted().source }
    }
    return dedupeToolErrorOutput(errorText(), formatted().source)
  })
  const hasError = () => failure().error.trim().length > 0
  const hasOutput = () => failure().output.trim().length > 0
  const hasDetail = () => hasOutput() || hasError()
  const duration = () => terminalDuration(props.event.durationMs, props.event.status)
  const metadataBudget = () => Math.max(0, Math.min(26, props.width - 16))
  const metadataValue = (chevron: boolean) =>
    [duration(), chevron ? (props.expanded ? "▾" : "▸") : ""].filter(Boolean).join(" · ")
  const columnsFor = (chevron: boolean) => {
    const meta = clipCells(metadataValue(chevron), metadataBudget())
    return ledgerColumns(
      props.width,
      Bun.stringWidth(displayAction()),
      meta ? Bun.stringWidth(meta) + 1 : 0,
    )
  }
  const targetFits = () => {
    const columns = columnsFor(hasDetail() || targetMultiline())
    return (
      clipCells(flatTarget(), columns.target, terminalFileTarget(props.event.name)) === flatTarget()
    )
  }
  const canExpand = () => hasDetail() || targetMultiline() || !targetFits()
  const metadata = () => clipCells(metadataValue(canExpand()), metadataBudget())
  const columns = () => columnsFor(canExpand())
  const actionText = () => clipCells(displayAction(), columns().action)
  const targetText = () =>
    clipCells(flatTarget(), columns().target, terminalFileTarget(props.event.name))
  const hiddenTarget = () => targetMultiline() || targetText() !== flatTarget()
  const readOutput = createMemo(() =>
    props.event.name === "read_file" ? stripReadFileLineNumbers(formatted().lines) : null,
  )
  const displayLines = () => readOutput()?.lines ?? formatted().lines
  const displaySource = () => {
    const read = readOutput()
    return read ? read.lines.join("\n") : formatted().source
  }
  const outputLines = createMemo(() => displayLines().slice(0, MAX_ACTOR_TOOL_LINES))
  const totalLines = () => displayLines().length
  const innerWidth = () => Math.max(1, props.width - 2)
  const isCodeTool = () => props.event.name === "read_file" || props.event.name === "write_file"
  const jsonHeader = () => `output · json · ${lineLabel(totalLines())}`
  const toggle = () => {
    if (canExpand()) props.onToggle()
  }
  return (
    <box
      id={`actor-tool-${props.event.id}`}
      flexDirection="column"
      width="100%"
      minWidth={0}
      flexShrink={0}
    >
      <box
        flexDirection="row"
        gap={1}
        width="100%"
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
            toggle()
          }
          down = null
        }}
      >
        <text fg={statusColor()} width={1} flexShrink={0} wrapMode="none">
          {Bun.stringWidth(status().symbol) === 1 ? status().symbol : "."}
        </text>
        <text
          fg={theme.muted}
          bg={theme.panelAlt}
          width={columns().action}
          flexShrink={0}
          wrapMode="none"
        >
          {actionText()}
        </text>
        <text fg={theme.text} flexGrow={1} flexShrink={1} minWidth={0} wrapMode="none">
          {targetText() || " "}
        </text>
        <Show when={metadata()}>
          <text fg={theme.dim} wrapMode="none" flexShrink={0}>
            {metadata()}
          </text>
        </Show>
      </box>
      <Show when={props.expanded && canExpand()}>
        <box flexDirection="column" minWidth={0} flexShrink={0}>
          <Show when={hiddenTarget()}>
            <box flexDirection="column" minWidth={0} paddingX={1}>
              <text fg={theme.dim} wrapMode="none">
                {action() === "$" ? "command" : displayAction()}
              </text>
              <text fg={theme.text} wrapMode="word">
                {target().trimEnd() || " "}
              </text>
            </box>
          </Show>
          <Show when={hasError()}>
            <box paddingX={1} minWidth={0}>
              <text fg={theme.error} wrapMode="word">
                {failure().error}
              </text>
            </box>
          </Show>
          <Show when={hasOutput()}>
            <Show
              when={formatted().kind === "json" || isCodeTool()}
              fallback={
                <box flexDirection="column" width="100%" minWidth={0} paddingX={1}>
                  <box
                    flexDirection="row"
                    gap={1}
                    minWidth={0}
                    backgroundColor={theme.panelAlt}
                    paddingX={1}
                  >
                    <text fg={theme.muted} flexGrow={1} minWidth={0} wrapMode="none">
                      {clipCells(
                        `output · ${lineLabel(totalLines())}`,
                        Math.max(1, innerWidth() - 10),
                      )}
                    </text>
                    <CopyControl source={displaySource} />
                  </box>
                  <Index each={outputLines()}>
                    {(line) => (
                      <text fg={theme.muted} wrapMode="word">
                        {line() || " "}
                      </text>
                    )}
                  </Index>
                </box>
              }
            >
              <CodeBlock
                lines={outputLines()}
                language={formatted().kind === "json" ? "json" : fileType(summary())}
                header={formatted().kind === "json" ? jsonHeader() : undefined}
                width={innerWidth()}
                source={displaySource()}
                start={readOutput()?.start}
              />
            </Show>
          </Show>
          <Show when={hasOutput() && totalLines() > MAX_ACTOR_TOOL_LINES}>
            <box paddingX={1}>
              <text fg={theme.dim} wrapMode="none">
                {`… ${totalLines() - MAX_ACTOR_TOOL_LINES} lines omitted (display limit ${MAX_ACTOR_TOOL_LINES})`}
              </text>
            </box>
          </Show>
        </box>
      </Show>
    </box>
  )
}

function JobEventView(props: { event: Extract<ActorEvent, { kind: "job" }>; width: number }) {
  const theme = useTheme()
  const status = () => terminalStatus(actorTerminalStatus(props.event.status))
  const statusColor = () => theme[status().tone]
  const statusText = () => sanitizeTerminalText(props.event.status).trim() || "running"
  const command = () =>
    sanitizeTerminalText(props.event.command ?? "")
      .replace(/[\r\n\t]/g, " ")
      .trim()
  const lines = () => {
    const count = Number.isFinite(props.event.lines)
      ? Math.max(0, Math.floor(props.event.lines))
      : 0
    return lineLabel(count)
  }
  const exit = () => {
    if (props.event.exitCode === null || props.event.exitCode === undefined) return ""
    return `exit ${props.event.exitCode}`
  }
  const metadata = () => {
    const value = [statusText(), lines(), exit()].filter(Boolean).join(" · ")
    return clipCells(value, Math.max(0, Math.min(32, props.width - 18)))
  }
  const tail = createMemo(() =>
    sanitizeTerminalText(props.event.outputTail ?? "").replace(/\n+$/, ""),
  )
  const tailAll = () => (tail() ? tail().split("\n") : [])
  const hiddenTail = () => Math.max(0, tailAll().length - MAX_ACTOR_JOB_LINES)
  const tailLines = () => tailAll().slice(-MAX_ACTOR_JOB_LINES)
  const tailHeader = () =>
    hiddenTail() > 0
      ? `bash · last ${tailLines().length} of ${tailAll().length} lines`
      : `bash · ${lineLabel(tailAll().length)}`
  const commandText = () =>
    clipCells(command(), Math.max(1, props.width - 7 - Bun.stringWidth(metadata())))
  const innerWidth = () => Math.max(1, props.width - 2)
  return (
    <box
      id={`actor-job-${props.event.id}`}
      flexDirection="column"
      width="100%"
      minWidth={0}
      flexShrink={0}
    >
      <box flexDirection="row" gap={1} width="100%" minWidth={0} flexShrink={0}>
        <text fg={statusColor()} width={1} flexShrink={0} wrapMode="none">
          {Bun.stringWidth(status().symbol) === 1 ? status().symbol : "."}
        </text>
        <text fg={theme.muted} bg={theme.panelAlt} flexShrink={0} wrapMode="none">
          {"job"}
        </text>
        <text fg={theme.text} flexGrow={1} flexShrink={1} minWidth={0} wrapMode="none">
          {commandText() || "background job"}
        </text>
        <Show when={metadata()}>
          <text fg={theme.dim} flexShrink={0} wrapMode="none">
            {metadata()}
          </text>
        </Show>
      </box>
      <Show when={tailLines().length > 0}>
        <box flexDirection="column" minWidth={0} flexShrink={0}>
          <Show when={hiddenTail() > 0}>
            <box paddingX={1}>
              <text fg={theme.dim} wrapMode="none">
                {`… ${hiddenTail()} earlier ${hiddenTail() === 1 ? "line" : "lines"}`}
              </text>
            </box>
          </Show>
          <CodeBlock
            lines={tailLines()}
            language="bash"
            header={tailHeader()}
            width={innerWidth()}
            source={tail()}
          />
        </box>
      </Show>
    </box>
  )
}

function DiffEventView(props: { event: Extract<ActorEvent, { kind: "diff" }> }) {
  const path = () => sanitizeTerminalText(props.event.path)
  const patch = () => sanitizeTerminalText(props.event.patch)
  return (
    <box flexDirection="column" width="100%" minWidth={0} flexShrink={0}>
      <DiffView patch={patch()} path={path()} embedded />
    </box>
  )
}

function NoticeEventView(props: { event: Extract<ActorEvent, { kind: "notice" }> }) {
  const theme = useTheme()
  const color = () => {
    if (props.event.tone === "error") return theme.error
    if (props.event.tone === "warning") return theme.warning
    return theme.accent
  }
  const glyph = () => {
    if (props.event.tone === "error") return "×"
    if (props.event.tone === "warning") return "!"
    return "ℹ"
  }
  const text = () => sanitizeTerminalText(props.event.text)
  return (
    <box flexDirection="row" gap={1} width="100%" minWidth={0} flexShrink={0}>
      <text fg={color()} width={1} flexShrink={0} wrapMode="none">
        {Bun.stringWidth(glyph()) === 1 ? glyph() : "•"}
      </text>
      <text fg={color()} flexGrow={1} flexShrink={1} minWidth={0} wrapMode="word">
        {text() || " "}
      </text>
    </box>
  )
}

function EventView(props: {
  event: ActorEvent
  width: number
  expanded: boolean
  onToggle: () => void
}) {
  return (
    <Switch>
      <Match when={props.event.kind === "message"}>
        <MessageEventView event={props.event as Extract<ActorEvent, { kind: "message" }>} />
      </Match>
      <Match when={props.event.kind === "tool"}>
        <ToolEventView
          event={props.event as Extract<ActorEvent, { kind: "tool" }>}
          width={props.width}
          expanded={props.expanded}
          onToggle={props.onToggle}
        />
      </Match>
      <Match when={props.event.kind === "job"}>
        <JobEventView
          event={props.event as Extract<ActorEvent, { kind: "job" }>}
          width={props.width}
        />
      </Match>
      <Match when={props.event.kind === "diff"}>
        <DiffEventView event={props.event as Extract<ActorEvent, { kind: "diff" }>} />
      </Match>
      <Match when={props.event.kind === "notice"}>
        <NoticeEventView event={props.event as Extract<ActorEvent, { kind: "notice" }>} />
      </Match>
    </Switch>
  )
}

export function ActorTimeline(props: {
  events: ActorEvent[]
  width: number
  legacyText?: string
  reportText?: string
  reportTruncated?: boolean
  error?: string
}) {
  const theme = useTheme()
  const [expandedTools, setExpandedTools] = createSignal<ReadonlySet<string>>(new Set())
  const toggleTool = (id: string) => {
    setExpandedTools((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const report = createMemo(() => sanitizeTerminalText(props.reportText ?? "").trim())
  const displayEvents = createMemo(() => {
    const reportText = report()
    if (!reportText || props.events.length === 0) return props.events
    let lastMessage = -1
    for (let index = 0; index < props.events.length; index += 1) {
      if (props.events[index]?.kind === "message") lastMessage = index
    }
    const event = lastMessage >= 0 ? props.events[lastMessage] : undefined
    if (event?.kind !== "message") return props.events
    const prefix = sanitizeTerminalText(event.text).trim()
    if (!prefix || !reportText.startsWith(prefix)) return props.events
    return props.events.filter((_, index) => index !== lastMessage)
  })
  const indexed = createMemo(() => {
    const keys: string[] = []
    const events = new Map<string, ActorEvent>()
    const occurrences = new Map<string, number>()
    displayEvents().forEach((event, index) => {
      const base = eventBaseKey(event, index)
      const seen = occurrences.get(base) ?? 0
      occurrences.set(base, seen + 1)
      const key = seen === 0 ? base : `${base}#${seen}`
      keys.push(key)
      events.set(key, event)
    })
    return { keys, events }
  })
  const toolExpanded = (event: ActorEvent) => event.kind === "tool" && expandedTools().has(event.id)
  const toggleEvent = (event: ActorEvent) => {
    if (event.kind === "tool") toggleTool(event.id)
  }
  const showReport = () => report().length > 0 && !reportMatchesMessage(report(), displayEvents())
  const legacy = createMemo(() => sanitizeTerminalText(props.legacyText ?? ""))
  const legacyLines = createMemo(() => {
    const output = legacy()
      .replace(/\r\n/g, "\n")
      .split("\n")
      .map((line) => line.trimEnd())
    return output.length > MAX_ACTOR_LEGACY_LINES
      ? ["[earlier lines omitted]", ...output.slice(-MAX_ACTOR_LEGACY_LINES)]
      : output
  })
  const error = createMemo(() => sanitizeTerminalText(props.error ?? "").trim())
  const showError = () => {
    const text = error()
    if (!text) return false
    return !props.events.some(
      (event) =>
        event.kind === "notice" &&
        event.tone === "error" &&
        sanitizeTerminalText(event.text).trim().includes(text),
    )
  }
  return (
    <box flexDirection="column" width="100%" minWidth={0} flexShrink={0}>
      <For each={indexed().keys}>
        {(key) => {
          const event = () => indexed().events.get(key)
          return (
            <Show when={event()}>
              {(current) => (
                <EventView
                  event={current()}
                  width={props.width}
                  expanded={toolExpanded(current())}
                  onToggle={() => toggleEvent(current())}
                />
              )}
            </Show>
          )
        }}
      </For>
      <Show when={showReport()}>
        <box flexDirection="column" width="100%" minWidth={0} flexShrink={0}>
          <MarkdownText content={report()} streaming={false} />
          <Show when={props.reportTruncated}>
            <text fg={theme.warning} wrapMode="word">
              report truncated · open full transcript for the complete report
            </text>
          </Show>
        </box>
      </Show>
      <Show when={props.events.length === 0 && legacy().trim().length > 0}>
        <box flexDirection="column" width="100%" minWidth={0} flexShrink={0}>
          <text fg={theme.dim} wrapMode="word">
            recent activity
          </text>
          <Index each={legacyLines()}>
            {(line) => (
              <text fg={theme.text} width="100%" minWidth={0} flexShrink={0} wrapMode="word">
                {line() || " "}
              </text>
            )}
          </Index>
        </box>
      </Show>
      <Show when={showError()}>
        <box flexDirection="row" gap={1} width="100%" minWidth={0} flexShrink={0}>
          <text fg={theme.error} width={1} flexShrink={0} wrapMode="none">
            {"×"}
          </text>
          <text fg={theme.error} flexGrow={1} flexShrink={1} minWidth={0} wrapMode="word">
            {`Error: ${error()}`}
          </text>
        </box>
      </Show>
    </box>
  )
}
