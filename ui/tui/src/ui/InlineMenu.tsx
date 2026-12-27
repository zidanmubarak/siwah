import { TextAttributes } from "@opentui/core"
import { For, Show } from "solid-js"
import { overlaySurface, type ThemeColor } from "../theme"
import { clipCells, windowStart } from "../util"
import { useDimensions, useLayout, useTheme } from "./context"
import { matchSegments } from "./dock"

export type InlineItem = { label: string; detail?: string; value: string; icon?: string }

/** Shared borderless surface for explicit palette and implicit completions. */
export function InlineMenu(props: {
  title: string
  items: InlineItem[]
  selected: number
  onSelect: (item: InlineItem) => void
  onMouseScroll?: (direction: "up" | "down", delta: number) => void
  maxRows?: number
  width?: number
  showCompactDetail?: boolean
  chrome?: number
  query?: string
  search?: boolean
  hint?: string
}) {
  const theme = useTheme()
  const dimensions = useDimensions()
  const layout = useLayout()
  const next = () => layout === "next"
  const width = () => Math.max(1, props.width ?? dimensions().width - 4)
  const padding = () => (width() >= 8 ? 1 : 0)
  const usable = () => width() - 2 * padding()
  const showDetail = () => usable() >= (props.showCompactDetail ? 36 : 58)
  const labelWidth = () => (showDetail() ? Math.floor(usable() * 0.42) : usable())
  const rows = () => Math.max(1, Math.min(props.maxRows ?? 7, Math.max(1, props.items.length)))
  const chrome = () => props.chrome ?? 2
  const selected = () => Math.max(0, Math.min(props.selected, props.items.length - 1))
  const start = () => windowStart(selected(), props.items.length, rows())
  const visible = () => props.items.slice(start(), start() + rows())
  const windowed = () => props.items.length > rows()
  const counter = () => {
    const total = props.items.length
    if (!total) return "0 results"
    if (!windowed()) return `${selected() + 1}/${total}`
    const end = Math.min(total, start() + rows())
    return `${selected() + 1}/${total} [${start() + 1}-${end}]`
  }
  const showCounter = () => usable() >= 24
  const titleWidth = () =>
    Math.max(1, usable() - (showCounter() ? Bun.stringWidth(counter()) + 1 : 0))
  const title = () =>
    props.search ? `⌕ ${props.query ? `${props.query}▏` : "Search commands…"}` : props.title
  const hint = () => {
    const base = props.hint ?? "↑↓ navigate · enter select · esc dismiss"
    return windowed() ? `↕ ${base}` : base
  }
  const highlight = (value: string, color: ThemeColor, active: boolean) => {
    if (next() && !active) return <span style={{ fg: color }}>{value}</span>
    return (
      <For each={matchSegments(value, props.query ?? "")}>
        {(segment) => (
          <span
            style={{
              fg: segment.match ? theme.accent : color,
              attributes: segment.match ? TextAttributes.BOLD : 0,
            }}
          >
            {segment.text}
          </span>
        )}
      </For>
    )
  }
  return (
    <box
      id={props.search ? "dock-palette-menu" : "inline-menu"}
      backgroundColor={overlaySurface(theme, next() ? "panelAlt" : "panel")}
      flexDirection="column"
      flexShrink={0}
      paddingX={padding()}
      width={width()}
      height={rows() + chrome()}
      onMouseScroll={(event) => {
        event.stopPropagation()
        const direction = event.scroll?.direction
        if (direction !== "up" && direction !== "down") return
        props.onMouseScroll?.(direction, event.scroll?.delta ?? 1)
      }}
    >
      <Show when={chrome() >= 1}>
        <box
          flexDirection="row"
          gap={showCounter() ? 1 : 0}
          height={1}
          backgroundColor={props.search && !next() ? overlaySurface(theme, "panelAlt") : undefined}
        >
          <text
            fg={props.search ? theme.text : theme.muted}
            wrapMode="none"
            flexGrow={1}
            minWidth={0}
          >
            {clipCells(title(), titleWidth(), props.search && Boolean(props.query))}
          </text>
          <Show when={showCounter()}>
            <text fg={theme.dim} wrapMode="none" flexShrink={0}>
              {counter()}
            </text>
          </Show>
        </box>
      </Show>
      <Show when={props.items.length === 0}>
        <text fg={theme.muted} wrapMode="none">
          {clipCells("No matching entries.", usable())}
        </text>
      </Show>
      <For each={visible()}>
        {(item, index) => {
          const row = () => start() + index()
          const active = () => row() === selected()
          const prefix = () => (usable() >= 4 ? (active() ? "› " : "  ") : "")
          const fileIcon = () => (item.icon && labelWidth() >= 10 ? `${item.icon} ` : "")
          const label = () =>
            clipCells(
              item.label,
              Math.max(1, labelWidth() - Bun.stringWidth(prefix() + fileIcon())),
            )
          return (
            <box
              flexDirection="row"
              gap={showDetail() ? 1 : 0}
              height={1}
              backgroundColor={active() ? theme.selection : undefined}
              onMouseDown={() => props.onSelect(item)}
            >
              <text
                width={labelWidth()}
                flexShrink={0}
                fg={active() ? theme.accent : theme.text}
                wrapMode="none"
              >
                <span style={{ fg: active() ? theme.accent : theme.dim }}>
                  {prefix()}
                  {fileIcon()}
                </span>
                {highlight(label(), active() ? theme.accent : theme.text, active())}
              </text>
              <Show when={item.detail && showDetail()}>
                <text
                  fg={active() ? theme.text : theme.muted}
                  wrapMode="none"
                  flexShrink={1}
                  minWidth={0}
                >
                  {highlight(
                    clipCells(
                      item.detail ?? "",
                      Math.max(0, usable() - labelWidth() - 1),
                      props.showCompactDetail,
                    ),
                    active() ? theme.text : theme.muted,
                    active(),
                  )}
                </text>
              </Show>
            </box>
          )
        }}
      </For>
      <Show when={chrome() >= 2}>
        <text fg={theme.dim} wrapMode="none">
          {clipCells(hint(), usable())}
        </text>
      </Show>
    </box>
  )
}
