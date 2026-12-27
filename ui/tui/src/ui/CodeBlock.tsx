import type { MouseEvent } from "@opentui/core"
import { useRenderer } from "@opentui/solid"
import { createMemo, Index, Show } from "solid-js"
import { clipCells, copyText } from "../util"
import { useStore, useTheme } from "./context"
import { normalizeLanguage, prismColor } from "./prism"
import { highlightLines, type SyntaxSegment } from "./syntax"

/** Only an explicit left click copies; it never bubbles into a tool/diff toggle. */
export function CopyControl(props: { source: () => string; label?: string }) {
  const renderer = useRenderer()
  const store = useStore()
  const theme = useTheme()
  let down: { x: number; y: number } | undefined
  const copy = () => {
    const source = props.source()
    if (!source) return
    let copied = false
    try {
      if (renderer.isOsc52Supported()) copied = renderer.copyToClipboardOSC52(source)
    } catch {
      copied = false
    }
    if (!copied) copied = copyText(source)
    store.notify(
      copied ? `Copied ${source.length} characters` : "Copy failed; select the text and try again",
      copied ? "success" : "warning",
    )
  }
  return (
    <text
      fg={theme.muted}
      flexShrink={0}
      wrapMode="none"
      onMouseDown={(event: MouseEvent) => {
        event.stopPropagation()
        down = event.button === 0 ? { x: event.x, y: event.y } : undefined
      }}
      onMouseUp={(event: MouseEvent) => {
        event.stopPropagation()
        const start = down
        down = undefined
        if (
          start &&
          event.button === 0 &&
          Math.abs(start.x - event.x) <= 1 &&
          Math.abs(start.y - event.y) <= 1
        )
          copy()
      }}
    >
      {props.label ?? "copy"}
    </text>
  )
}

/** Keep the text renderable stable during streaming; gutter is a separate cell. */
function CodeLine(props: {
  line: string
  segments: SyntaxSegment[]
  number: number
  gutter: number
  added?: boolean
}) {
  const theme = useTheme()
  const segments = createMemo(() =>
    props.line.length > 0 ? props.segments : [{ text: " ", kind: "text" as const }],
  )
  return (
    <box
      flexDirection="row"
      width="100%"
      minWidth={0}
      backgroundColor={props.added ? theme.diffAddedBg : undefined}
    >
      <Show when={props.gutter > 0}>
        <text fg={theme.dim} width={props.gutter + 1} flexShrink={0} wrapMode="none">
          {`${String(props.number).padStart(props.gutter)} `}
        </text>
      </Show>
      <Show when={props.added}>
        <text fg={theme.success} width={2} flexShrink={0} wrapMode="none">
          {"+ "}
        </text>
      </Show>
      <text fg={theme.text} flexGrow={1} minWidth={0} wrapMode="word">
        <Index each={segments()}>
          {(segment) => (
            <span style={{ fg: prismColor(theme, segment().kind) }}>{segment().text}</span>
          )}
        </Index>
      </text>
    </box>
  )
}

export function CodeBlock(props: {
  lines: string[]
  language?: string
  label?: string
  header?: string
  added?: boolean
  width: number
  relative?: boolean
  source?: string
  start?: number
}) {
  const theme = useTheme()
  const language = () => normalizeLanguage(props.language)
  const highlighted = createMemo(() => highlightLines(props.lines, language()))
  const displayLabel = () => {
    if (props.label !== undefined) return props.label
    const normalized = language()
    return normalized === "text" ? "code" : normalized
  }
  const firstNumber = () => props.start ?? 1
  const lastNumber = () =>
    firstNumber() + Math.max(0, props.lines.length > 0 ? props.lines.length - 1 : 0)
  const gutter = () => (props.width >= 24 ? Math.max(2, String(lastNumber()).length) : 0)
  const source = () => props.source ?? props.lines.join("\n")
  return (
    <box
      flexDirection="column"
      width="100%"
      minWidth={0}
      backgroundColor={theme.panel}
      paddingX={1}
    >
      <box flexDirection="row" gap={1} minWidth={0} backgroundColor={theme.panelAlt} paddingX={1}>
        <Show
          when={props.header !== undefined}
          fallback={
            <>
              <text fg={theme.muted} flexGrow={1} minWidth={0} wrapMode="none">
                {clipCells(displayLabel(), Math.max(1, props.width - 10))}
              </text>
              <Show when={props.width >= 42}>
                <text
                  fg={theme.dim}
                  flexShrink={0}
                  wrapMode="none"
                >{`${props.lines.length} ${props.relative ? "snippet " : ""}${props.lines.length === 1 ? "line" : "lines"}`}</text>
              </Show>
            </>
          }
        >
          <text fg={theme.muted} flexGrow={1} minWidth={0} wrapMode="none">
            {clipCells(props.header ?? "", Math.max(1, props.width - 10))}
          </text>
        </Show>
        <CopyControl source={source} />
      </box>
      <Index each={props.lines}>
        {(line, index) => (
          <CodeLine
            line={line()}
            segments={highlighted()[index] ?? []}
            number={firstNumber() + index}
            gutter={gutter()}
            added={props.added}
          />
        )}
      </Index>
    </box>
  )
}
