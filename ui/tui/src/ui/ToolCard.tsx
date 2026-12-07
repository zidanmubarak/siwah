import type { BoxRenderable, MouseEvent } from "@opentui/core"
import { createMemo, createSignal, For, Index, Show } from "solid-js"
import type { DiffBlock, ToolView } from "../state"
import { clipCells, clipLines, fileType, toolCallSummary } from "../util"
import { CodeBlock } from "./CodeBlock"
import { useDimensions, useStore, useTheme } from "./context"
import { DiffView, parseUnifiedDiff } from "./DiffView"

import { terminalAction, terminalDuration, terminalStatus } from "./terminalTool"

export const MAX_TOOL_LINES = 1000

export function ToolCard(props: { tool: ToolView; diff?: DiffBlock }) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  let down: { x: number; y: number } | null = null
  let header: BoxRenderable | undefined
  const isBash = () => props.tool.name === "bash" || props.tool.summary.trimStart().startsWith("$")
  const isEdit = () => props.tool.name === "edit_file" || props.tool.edited === true
  const isWrite = () => props.tool.name === "write_file" && !isEdit()
  const isCode = () => props.tool.name === "read_file" || isWrite()
  const summary = () => toolCallSummary(props.tool.name, props.tool.summary)
  const action = () =>
    terminalAction(props.tool.name, isEdit(), isBash() || summary().startsWith("$"))
  const target = () => {
    const value = summary()
    if (action() === "$") return value.replace(/^\$\s?/, "")
    const cell =
      props.tool.name === "edit_notebook"
        ? /^@@ [^\n]*? @@ (cell \d+ \([^\n]*\))$/m.exec(props.diff?.patch ?? "")?.[1]
        : undefined
    return [cell, value].filter(Boolean).join(" · ")
  }
  const label = () => [action(), target()].filter(Boolean).join(" ")
  let root: BoxRenderable | undefined
  const [measuredWidth, setMeasuredWidth] = createSignal(0)
  const width = () => measuredWidth() || Math.max(0, dimensions().width - 6)
  const bodyWidth = () => Math.max(1, width() - 4)
  const expanded = () => store.isToolExpanded(props.tool.id)
  const status = () => terminalStatus(props.tool.status)
  const statusColor = () => theme[status().tone]
  const metadata = () => {
    const state = props.tool.status
    const value = [
      state === "ok" ? (expanded() ? "done" : "") : state,
      terminalDuration(props.tool.durationMs, state),
    ]
      .filter(Boolean)
      .join(" · ")
    return clipCells(value, Math.max(0, Math.min(26, width() - 10)))
  }
  const diffRows = createMemo(() => (props.diff ? parseUnifiedDiff(props.diff.patch) : []))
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
  const showCounts = () =>
    Boolean(props.diff) &&
    !expanded() &&
    width() >= 38 + Bun.stringWidth(metadata()) + Bun.stringWidth(diffLabel())
  const labelWidth = () =>
    Math.max(
      0,
      width() -
        4 -
        (metadata() ? Bun.stringWidth(metadata()) + 1 : 0) -
        (showCounts() ? Bun.stringWidth(diffLabel()) + 1 : 0),
    )
  const flatTarget = () => target().replace(/[\r\n\t]/g, " ")
  const fileTarget = () =>
    ["read_file", "write_file", "edit_file", "read_notebook", "edit_notebook", "list_dir"].includes(
      props.tool.name,
    )
  const actionText = () => (expanded() ? action() : clipCells(action(), labelWidth()))
  const targetText = () => {
    if (expanded()) return target() ? ` ${target()}` : ""
    const budget = labelWidth() - Bun.stringWidth(actionText()) - 1
    return flatTarget() && budget > 0 ? ` ${clipCells(flatTarget(), budget, fileTarget())}` : ""
  }
  const labelTruncated = () => {
    const prefix = clipCells(action(), labelWidth())
    const budget = labelWidth() - Bun.stringWidth(prefix) - 1
    const suffix =
      flatTarget() && budget > 0 ? ` ${clipCells(flatTarget(), budget, fileTarget())}` : ""
    return `${prefix}${suffix}` !== label()
  }
  const outputLines = createMemo(() => {
    const output = (props.tool.output || "").replace(/\r/g, "").replace(/\n+$/, "")
    return output ? output.split("\n") : []
  })
  const hasError = () => props.tool.status === "error" && Boolean(props.tool.error?.trim())
  const canExpand = () =>
    labelTruncated() || Boolean(props.diff) || outputLines().length > 0 || hasError()
  const toggle = () => {
    if (canExpand() || expanded()) store.toggleTool(props.tool.id)
  }
  const click = (event: MouseEvent) => {
    if (!down || event.button !== 0) return false
    return Math.abs(event.x - down.x) <= 1 && Math.abs(event.y - down.y) <= 1
  }
  const lines = createMemo(() =>
    expanded() && (!props.diff || props.tool.status === "error")
      ? outputLines().slice(0, MAX_TOOL_LINES)
      : [],
  )
  // Some failed shell tools only supply output, not a separate error field.
  const errorExcerpt = () => {
    const error = props.tool.error?.split(/\r?\n/).find((line) => line.trim())
    if (error) return error
    const output = outputLines()
    return props.tool.status === "error" ? (output[output.length - 1] ?? "") : ""
  }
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
        gap={1}
        minWidth={0}
      >
        <text fg={statusColor()} width={1} flexShrink={0} wrapMode="none">
          {status().symbol}
        </text>
        <text fg={theme.dim} width={1} flexShrink={0} wrapMode="none">
          {expanded() ? "▾" : canExpand() ? "▸" : " "}
        </text>
        <text
          fg={theme.text}
          wrapMode={expanded() ? "word" : "none"}
          flexGrow={1}
          flexShrink={1}
          minWidth={0}
        >
          <span style={{ fg: action() === "$" ? theme.accent : theme.muted }}>{actionText()}</span>
          <span>{targetText()}</span>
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
      <For each={props.tool.children ?? []}>
        {(child) => (
          <text
            fg={child.status === "error" ? theme.error : theme.muted}
            paddingLeft={4}
            wrapMode="none"
          >
            {clipCells(
              `↳ ${child.name} · ${child.activity}`.replace(/[\r\n\t]/g, " "),
              bodyWidth(),
            )}
          </text>
        )}
      </For>
      <Show when={backgroundProgress()}>
        <text
          fg={props.tool.backgroundJob?.status === "failed" ? theme.error : theme.muted}
          paddingLeft={4}
          wrapMode="none"
        >
          {clipCells(`↳ ${backgroundProgress()}`, bodyWidth())}
        </text>
      </Show>
      <Show when={props.diff && expanded()}>
        <DiffView
          patch={props.diff?.patch ?? ""}
          path={props.diff?.path}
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
          paddingLeft={1}
          backgroundColor={theme.panel}
          marginLeft={4}
          minWidth={0}
        >
          <Show
            when={isCode() && props.tool.status !== "error"}
            fallback={
              <Index each={lines()}>
                {(line) => (
                  <text fg={theme.muted} wrapMode="word">
                    {line() || " "}
                  </text>
                )}
              </Index>
            }
          >
            <CodeBlock
              lines={lines()}
              language={codeFiletype() ?? "text"}
              added={isWrite()}
              relative={!isWrite()}
              width={bodyWidth()}
              source={props.tool.output}
            />
          </Show>
        </box>
      </Show>
      <Show
        when={
          expanded() &&
          (!props.diff || props.tool.status === "error") &&
          outputLines().length > MAX_TOOL_LINES
        }
      >
        <text fg={theme.dim} paddingLeft={4} wrapMode="none">
          {`… ${outputLines().length - MAX_TOOL_LINES} lines omitted (display limit ${MAX_TOOL_LINES})`}
        </text>
      </Show>
      <Show
        when={props.tool.status === "error" && (expanded() ? props.tool.error : errorExcerpt())}
      >
        <text fg={theme.error} wrapMode="word" paddingLeft={4}>
          {expanded()
            ? clipLines(props.tool.error ?? "", MAX_TOOL_LINES)
            : clipCells(errorExcerpt(), bodyWidth())}
        </text>
      </Show>
    </box>
  )
}
