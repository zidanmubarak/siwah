import type { BoxRenderable, MouseEvent } from "@opentui/core"
import { createEffect, createMemo, createSignal, Index, onCleanup, Show } from "solid-js"
import type { DiffBlock, ToolView } from "../state"
import { sanitizeTerminalText } from "../terminalText"
import { clipCells, clipLines, fileType, isDiffLike, toolCallSummary } from "../util"
import { ActorDetail } from "./ActorDetail"
import { CodeBlock, CopyControl } from "./CodeBlock"
import { useDimensions, useLayout, useStore, useTheme, useTokens } from "./context"
import { DiffView, parseUnifiedDiff } from "./DiffView"
import { elapsedLabel } from "./spark"
import {
  LEDGER_SHELL_PREVIEW_CELLS,
  ledgerAction,
  ledgerColumns,
  ledgerShellPreview,
  terminalAction,
  terminalDuration,
  terminalErrorExcerpt,
  terminalFileTarget,
  terminalStatus,
} from "./terminalTool"
import { dedupeToolErrorOutput, formatToolOutput, stripReadFileLineNumbers } from "./toolOutput"

export const MAX_TOOL_LINES = 1000

export function ToolCard(props: { tool: ToolView; diff?: DiffBlock; alternate?: boolean }) {
  const store = useStore()
  const theme = useTheme()
  const tokens = useTokens()
  const layout = useLayout()
  const next = () => layout === "next"
  const dimensions = useDimensions()
  let down: { x: number; y: number } | null = null
  let collapseDown: { x: number; y: number } | null = null
  let header: BoxRenderable | undefined
  const isBash = () => props.tool.name === "bash" || props.tool.summary.trimStart().startsWith("$")
  const isEdit = () => props.tool.name === "edit_file" || props.tool.edited === true
  const isWrite = () => props.tool.name === "write_file" && !isEdit()
  const isCode = () => props.tool.name === "read_file" || isWrite()
  const summary = createMemo(() =>
    sanitizeTerminalText(
      toolCallSummary(props.tool.name, sanitizeTerminalText(props.tool.summary ?? "")),
    ),
  )
  const action = () =>
    terminalAction(props.tool.name, isEdit(), isBash() || summary().startsWith("$"))
  const target = () => {
    const value = summary()
    if (action() === "$") return sanitizeTerminalText(value.replace(/^\$\s?/, ""))
    const cell =
      props.tool.name === "edit_notebook"
        ? /^@@ [^\n]*? @@ (cell \d+ \([^\n]*\))$/m.exec(props.diff?.patch ?? "")?.[1]
        : undefined
    return sanitizeTerminalText([cell, value].filter(Boolean).join(" · "))
  }
  const displayAction = () => ledgerAction(action(), props.tool.name)
  let root: BoxRenderable | undefined
  const [measuredWidth, setMeasuredWidth] = createSignal(0)
  const width = () => measuredWidth() || Math.max(0, dimensions().width - 6)
  const bodyWidth = () => Math.max(1, width() - 4)
  const expanded = () => store.isToolExpanded(props.tool.id)
  const formatted = createMemo(() =>
    formatToolOutput(typeof props.tool.output === "string" ? props.tool.output : ""),
  )
  const embeddedDiff = createMemo(() => {
    if (props.diff || isCode() || props.tool.status === "error") return ""
    if (formatted().kind !== "text") return ""
    const source = formatted().source
    return isDiffLike(source) ? source : ""
  })
  const activePatch = () => props.diff?.patch ?? embeddedDiff()
  const showRawOutput = () => (!props.diff && !embeddedDiff()) || props.tool.status === "error"
  const errorText = createMemo(() => sanitizeTerminalText(props.tool.error ?? ""))
  const failure = createMemo(() =>
    props.tool.status === "error"
      ? dedupeToolErrorOutput(errorText(), formatted().source)
      : { error: errorText(), output: formatted().source },
  )
  const visibleError = () => failure().error
  const hasVisibleOutput = () => failure().output.trim().length > 0
  const status = () => terminalStatus(props.tool.status)
  const statusColor = () => theme[status().tone]
  const [clock, setClock] = createSignal(Date.now())
  createEffect(() => {
    if (props.tool.status !== "running" || props.tool.startedAt === undefined) return
    setClock(Date.now())
    const timer = setInterval(() => setClock(Date.now()), 1000)
    onCleanup(() => clearInterval(timer))
  })
  const elapsed = () => {
    if (props.tool.status !== "running" || props.tool.startedAt === undefined) return ""
    return elapsedLabel(props.tool.startedAt, clock())
  }
  const metadata = (): string => {
    const state = props.tool.status
    const duration = terminalDuration(props.tool.durationMs, state)
    const hasDetail =
      Boolean(props.diff) ||
      formatted().source.trim().length > 0 ||
      (props.tool.status === "error" && Boolean(errorText().trim()))
    const disclosure = hasDetail ? (expanded() ? "▾" : "▸") : ""
    const value = [
      state === "ok"
        ? expanded() || theme.name === "mono"
          ? "done"
          : ""
        : state === "running" && elapsed()
          ? `running ${elapsed()}`
          : state,
      duration,
      disclosure,
    ]
      .filter(Boolean)
      .join(" · ")
    return clipCells(value, Math.max(0, Math.min(26, width() - 12)))
  }
  const diffRows = createMemo(() => {
    const patch = activePatch()
    return patch ? parseUnifiedDiff(patch) : []
  })
  const counts = createMemo(() => {
    let added = 0
    let removed = 0
    for (const row of diffRows()) {
      if (row.kind === "add") added += 1
      if (row.kind === "remove") removed += 1
    }
    return { added, removed }
  })
  const diffLabel = () => `+${counts().added} -${counts().removed}`
  const diffPath = () => props.diff?.path ?? diffRows().find((row) => row.file)?.file
  const showCounts = () =>
    Boolean(activePatch()) &&
    !expanded() &&
    width() >= 38 + Bun.stringWidth(metadata()) + Bun.stringWidth(diffLabel())
  const columns = () =>
    ledgerColumns(
      width(),
      Bun.stringWidth(displayAction()),
      (metadata() ? Bun.stringWidth(metadata()) + 1 : 0) +
        (showCounts() ? Bun.stringWidth(diffLabel()) + 1 : 0),
    )
  const flatTarget = () => {
    const value = action() === "$" ? ledgerShellPreview(target(), store.session()?.cwd) : target()
    return sanitizeTerminalText(value).replace(/[\r\n\t]/g, " ")
  }
  const fileTarget = () => terminalFileTarget(props.tool.name)
  const actionText = () => clipCells(displayAction(), columns().action)
  const targetText = () =>
    clipCells(
      flatTarget(),
      action() === "$" ? Math.min(columns().target, LEDGER_SHELL_PREVIEW_CELLS) : columns().target,
      fileTarget(),
    )
  const labelTruncated = () => actionText() !== displayAction() || targetText() !== target()
  const fullTargetVisible = () => expanded() && (action() === "$" || labelTruncated())
  const outputLines = createMemo(() => formatted().lines)
  const readOutput = createMemo(() =>
    props.tool.name === "read_file" ? stripReadFileLineNumbers(outputLines()) : null,
  )
  const displayLines = () => readOutput()?.lines ?? outputLines()
  const displaySource = () => {
    const read = readOutput()
    return read ? read.lines.join("\n") : formatted().source
  }
  const lineLabel = (count: number) => `${count} ${count === 1 ? "line" : "lines"}`
  const jsonHeader = () => `output · json · ${lineLabel(outputLines().length)}`
  const liveTail = createMemo(() => {
    if (props.tool.status !== "running" || expanded()) return []
    const output = outputLines()
    if (output.length === 0) return []
    return output
      .slice(-2)
      .map((line) => clipCells(line.trimEnd() || " ", Math.max(1, bodyWidth() - 2)))
  })
  const hasError = () => props.tool.status === "error" && Boolean(errorText().trim())
  const canExpand = () =>
    action() === "$" ||
    labelTruncated() ||
    Boolean(activePatch()) ||
    outputLines().length > 0 ||
    hasError()
  const toggle = () => {
    if (canExpand() || expanded()) store.toggleTool(props.tool.id)
  }
  const click = (event: MouseEvent) => {
    if (!down || event.button !== 0) return false
    return Math.abs(event.x - down.x) <= 1 && Math.abs(event.y - down.y) <= 1
  }
  const collapseClick = (event: MouseEvent) => {
    if (!collapseDown || event.button !== 0) return false
    return Math.abs(event.x - collapseDown.x) <= 1 && Math.abs(event.y - collapseDown.y) <= 1
  }
  const lines = createMemo(() =>
    expanded() && showRawOutput() && hasVisibleOutput()
      ? displayLines().slice(0, MAX_TOOL_LINES)
      : [],
  )
  const errorDetail = createMemo(() => {
    if (props.tool.status !== "error") return ""
    if (!expanded()) return terminalErrorExcerpt(errorText(), outputLines())
    if (hasError()) return clipLines(visibleError(), MAX_TOOL_LINES)
    const output = outputLines()
    return output.length > MAX_TOOL_LINES
      ? terminalErrorExcerpt(null, output.slice(Math.max(MAX_TOOL_LINES, output.length - 80)))
      : ""
  })
  const backgroundProgress = () => {
    const job = props.tool.backgroundJob
    if (!job) return ""
    const lines = `${job.lines} output ${job.lines === 1 ? "line" : "lines"}`
    const exit = job.exitCode === null ? "" : ` · exit ${job.exitCode}`
    return `Background job ${job.status} · ${lines}${exit}`
  }
  const codeFiletype = () => (isCode() ? fileType(summary()) : null)

  return (
    <box
      id={`tool-${props.tool.id}`}
      flexDirection="column"
      width="100%"
      minWidth={0}
      flexGrow={0}
      flexShrink={0}
      ref={(node) => {
        root = node
      }}
      onSizeChange={() => {
        if (root) setMeasuredWidth(root.width)
      }}
      onMouseDown={(event) => {
        if (event.button === 0) down = { x: event.x, y: event.y }
      }}
      onMouseUp={(event) => {
        if (click(event)) {
          const top = header?.y ?? root?.y ?? 0
          const bottom = top + (header?.height ?? 1)
          if (down && down.y >= top && down.y < bottom && event.y >= top && event.y < bottom) {
            toggle()
          }
        }
        down = null
      }}
    >
      <box
        id={`tool-header-${props.tool.id}`}
        ref={(node) => {
          header = node
        }}
        flexDirection="row"
        height={1}
        flexShrink={0}
        gap={1}
        minWidth={0}
        backgroundColor={props.alternate ? theme.panel : theme.background}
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
        <text
          fg={action() === "$" && props.tool.status === "ok" ? theme.muted : theme.text}
          wrapMode="none"
          flexGrow={1}
          flexShrink={1}
          minWidth={0}
        >
          {targetText()}
        </text>
        <Show when={showCounts()}>
          <text wrapMode="none" flexShrink={0}>
            <span style={{ fg: theme.success }}>{`+${counts().added}`}</span>
            <span> </span>
            <span style={{ fg: theme.error }}>{`-${counts().removed}`}</span>
          </text>
        </Show>
        <Show when={metadata()}>
          <text
            fg={props.tool.status === "ok" ? theme.dim : statusColor()}
            wrapMode="none"
            flexShrink={0}
          >
            {metadata()}
          </text>
        </Show>
      </box>
      <Show when={next() && expanded() && canExpand()}>
        <box paddingX={1} height={1} flexShrink={0} minWidth={0}>
          <text fg={tokens.borderSubtle} wrapMode="none">
            {"─".repeat(Math.max(1, Math.max(1, bodyWidth() - 2)))}
          </text>
        </box>
      </Show>
      <Show when={fullTargetVisible()}>
        <box
          id={`tool-command-${props.tool.id}`}
          flexDirection="column"
          backgroundColor={theme.panel}
          paddingX={1}
          minWidth={0}
        >
          <text fg={theme.dim} wrapMode="none">
            {action() === "$" ? "command" : displayAction()}
          </text>
          <text fg={theme.text} wrapMode="word">
            {target() || " "}
          </text>
        </box>
      </Show>
      <Show when={liveTail().length > 0}>
        <box
          id={`tool-live-${props.tool.id}`}
          flexDirection="column"
          backgroundColor={theme.panel}
          paddingX={1}
          minWidth={0}
        >
          <Index each={liveTail()}>
            {(line) => (
              <text fg={theme.muted} wrapMode="none">
                {line()}
              </text>
            )}
          </Index>
        </box>
      </Show>
      <Index each={props.tool.children ?? []}>
        {(child) => (
          <ActorDetail
            id={`${props.tool.id}-${child().id}`}
            label={[child().name, child().description].filter(Boolean).join(" · ")}
            status={child().status}
            activity={child().activity}
            detail={child().trace}
            sessionId={child().id}
            transcriptTitle={[child().name, child().description].filter(Boolean).join(" · ")}
            events={child().events}
            reportText={child().text}
            reportTruncated={child().textTruncated}
            error={child().error}
            width={bodyWidth()}
          />
        )}
      </Index>
      <Show when={props.tool.backgroundJob}>
        {(job) => (
          <ActorDetail
            id={`${props.tool.id}-${job().id}`}
            label={backgroundProgress()}
            status={job().status}
            detail={job().outputTail}
            events={job().events}
            width={bodyWidth()}
          />
        )}
      </Show>
      <Show when={activePatch() && expanded()}>
        <DiffView
          patch={activePatch() ?? ""}
          path={diffPath()}
          embedded
          disclosure={false}
          expanded={expanded()}
          onToggle={toggle}
        />
      </Show>
      <Show when={lines().length > 0}>
        <box
          id={`tool-output-${props.tool.id}`}
          flexDirection="column"
          backgroundColor={theme.panel}
          minWidth={0}
        >
          <Show
            when={isCode() && props.tool.status !== "error"}
            fallback={
              <Show
                when={formatted().kind === "json"}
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
                          `output · ${lineLabel(outputLines().length)}`,
                          Math.max(1, bodyWidth() - 10),
                        )}
                      </text>
                      <CopyControl source={displaySource} />
                    </box>
                    <Index each={lines()}>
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
                  lines={lines()}
                  language="json"
                  header={jsonHeader()}
                  width={bodyWidth()}
                  source={displaySource()}
                />
              </Show>
            }
          >
            <CodeBlock
              lines={lines()}
              language={formatted().kind === "json" ? "json" : (codeFiletype() ?? "text")}
              header={formatted().kind === "json" ? jsonHeader() : undefined}
              added={isWrite()}
              relative={!isWrite()}
              width={bodyWidth()}
              source={displaySource()}
              start={readOutput()?.start}
            />
          </Show>
        </box>
      </Show>
      <Show
        when={
          expanded() &&
          showRawOutput() &&
          hasVisibleOutput() &&
          outputLines().length > MAX_TOOL_LINES
        }
      >
        <box paddingX={1}>
          <text fg={theme.dim} wrapMode="none">
            {`… ${outputLines().length - MAX_TOOL_LINES} lines omitted (display limit ${MAX_TOOL_LINES})`}
          </text>
        </box>
      </Show>
      <Show when={errorDetail()}>
        <box paddingX={1} minWidth={0}>
          <text
            id={`tool-error-${props.tool.id}`}
            fg={theme.error}
            wrapMode={expanded() ? "word" : "none"}
          >
            {expanded() ? errorDetail() : `× ${clipCells(errorDetail(), bodyWidth())}`}
          </text>
        </box>
      </Show>
      <Show when={next() && expanded()}>
        <box
          id={`tool-collapse-${props.tool.id}`}
          paddingX={1}
          height={1}
          flexShrink={0}
          minWidth={0}
          onMouseDown={(event) => {
            event.stopPropagation()
            collapseDown = event.button === 0 ? { x: event.x, y: event.y } : null
          }}
          onMouseUp={(event) => {
            event.stopPropagation()
            const hit = collapseClick(event)
            collapseDown = null
            if (hit) toggle()
          }}
        >
          <text fg={theme.accent} wrapMode="none">
            {"▾ collapse"}
          </text>
        </box>
      </Show>
    </box>
  )
}
