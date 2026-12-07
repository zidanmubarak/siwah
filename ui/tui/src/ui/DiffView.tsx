import { type BoxRenderable, type MouseEvent, ScrollBoxRenderable } from "@opentui/core"
import { createMemo, createSignal, createUniqueId, For, Index, Show } from "solid-js"
import { clipCells, fileType } from "../util"
import { CopyControl } from "./CodeBlock"
import { useDimensions, useTheme } from "./context"
import { type DiffMode, diffLayout, nextDiffMode, prismColor } from "./prism"
import { highlightLine } from "./syntax"

export type DiffRow = {
  kind: "add" | "remove" | "context" | "hunk" | "meta"
  text: string
  oldNumber: number | null
  newNumber: number | null
}

export type SplitRow = { left?: DiffRow; right?: DiffRow; meta?: DiffRow }

/** Align each replacement run without inventing context or losing unmatched lines. */
export function splitDiffRows(rows: DiffRow[]): SplitRow[] {
  const result: SplitRow[] = []
  let removed: DiffRow[] = []
  let added: DiffRow[] = []
  const flush = () => {
    for (let i = 0; i < Math.max(removed.length, added.length); i += 1) {
      result.push({ left: removed[i], right: added[i] })
    }
    removed = []
    added = []
  }
  for (const row of rows) {
    if (row.kind === "remove") removed.push(row)
    else if (row.kind === "add") added.push(row)
    else {
      flush()
      result.push(row.kind === "context" ? { left: row, right: row } : { meta: row })
    }
  }
  flush()
  return result
}

const MAX_ROWS = 600
const COLLAPSED_ROWS = 2

/**
 * Parse a unified diff into display rows.
 *
 * OpenTUI 0.8.3's native `<diff>` only paints the gutter with the added and
 * removed backgrounds, so the edited line itself stays on the terminal
 * background. A plain Text row per diff line lets us paint the entire row and
 * keeps the colors consistent across terminals.
 */
export function parseUnifiedDiff(patch: string): DiffRow[] {
  const rows: DiffRow[] = []
  let oldLine = 0
  let newLine = 0
  let inHunk = false
  for (const raw of patch.replace(/\r/g, "").split("\n")) {
    if (raw.startsWith("diff --git ")) inHunk = false
    if (!inHunk && (raw.startsWith("--- ") || raw.startsWith("+++ "))) continue
    if (raw.startsWith("@@")) {
      const match = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(raw)
      if (match) {
        inHunk = true
        oldLine = Number(match[1])
        newLine = Number(match[2])
      }
      rows.push({ kind: "hunk", text: raw, oldNumber: null, newNumber: null })
      continue
    }
    if (raw.startsWith("\\")) {
      rows.push({ kind: "meta", text: raw, oldNumber: null, newNumber: null })
      continue
    }
    const sign = raw[0]
    if (sign === "+") {
      rows.push({ kind: "add", text: raw.slice(1), oldNumber: null, newNumber: newLine })
      newLine += 1
    } else if (sign === "-") {
      rows.push({ kind: "remove", text: raw.slice(1), oldNumber: oldLine, newNumber: null })
      oldLine += 1
    } else if (sign === " ") {
      rows.push({ kind: "context", text: raw.slice(1), oldNumber: oldLine, newNumber: newLine })
      oldLine += 1
      newLine += 1
    } else if (raw.trim().length > 0) {
      rows.push({ kind: "meta", text: raw, oldNumber: null, newNumber: null })
    }
  }
  return rows
}

export function DiffView(props: {
  patch: string
  path?: string
  embedded?: boolean
  expanded?: boolean
  onToggle?: () => void
  disclosure?: boolean
}) {
  const theme = useTheme()
  const dimensions = useDimensions()
  let root: BoxRenderable | undefined
  const [layoutInset, setLayoutInset] = createSignal<number>()
  const contentWidth = () => Math.max(1, dimensions().width - (layoutInset() ?? 12))
  const [mode, setMode] = createSignal<DiffMode>("auto")
  const split = () => diffLayout(mode(), dimensions().width, contentWidth()) === "split"
  const parsed = createMemo(() => parseUnifiedDiff(props.patch))
  const counts = createMemo(() => {
    let added = 0
    let removed = 0
    for (const row of parsed()) {
      if (row.kind === "add") added += 1
      if (row.kind === "remove") removed += 1
    }
    return { added, removed }
  })
  const gutter = createMemo(() =>
    parsed().reduce(
      (width, row) =>
        Math.max(width, String(row.oldNumber ?? "").length, String(row.newNumber ?? "").length),
      3,
    ),
  )
  let modeDown: { x: number; y: number } | undefined
  const [localExpanded, setExpanded] = createSignal(false)
  const [hunkIndex, setHunkIndex] = createSignal(0)
  const expanded = () => props.expanded ?? localExpanded()
  let down: { x: number; y: number } | null = null
  const click = (event: MouseEvent) => {
    if (!down || event.button !== 0) return false
    return Math.abs(event.x - down.x) <= 1 && Math.abs(event.y - down.y) <= 1
  }
  const filetype = () => fileType(props.path ?? "")
  const rows = createMemo(() => {
    const all = parsed()
    if (all.length <= MAX_ROWS) return all
    return [
      ...all.slice(0, MAX_ROWS),
      {
        kind: "meta" as const,
        text: `… ${all.length - MAX_ROWS} more lines`,
        oldNumber: null,
        newNumber: null,
      },
    ]
  })
  const anchorPrefix = createUniqueId()
  const hunks = createMemo(() => rows().filter((row) => row.kind === "hunk"))
  const hunkIds = createMemo(
    () => new Map(hunks().map((row, index) => [row, `diff-${anchorPrefix}-hunk-${index}`])),
  )
  const hunkId = (row?: DiffRow) => (row ? hunkIds().get(row) : undefined)
  const activeHunk = () => Math.min(hunkIndex(), hunks().length - 1)
  const hasNavigation = () => expanded() && hunks().length > 1
  const moveHunk = (offset: number) => {
    const index = Math.max(0, Math.min(hunks().length - 1, activeHunk() + offset))
    const target = hunkIds().get(hunks()[index])
    if (!target || index === activeHunk()) return
    setHunkIndex(index)
    let container = root?.parent
    while (container && !(container instanceof ScrollBoxRenderable)) container = container.parent
    if (container instanceof ScrollBoxRenderable) {
      container.scrollChildIntoView(target, { align: "start" })
    }
  }
  const shouldCollapse = () => rows().length > 4
  const changedRows = () => rows().filter((row) => row.kind === "add" || row.kind === "remove")
  const visibleRows = () => {
    if (expanded() || !shouldCollapse()) return rows()
    const changed = changedRows()
    return changed.length > 0 ? changed.slice(0, COLLAPSED_ROWS) : rows().slice(0, COLLAPSED_ROWS)
  }
  const paired = createMemo(() => splitDiffRows(rows()))
  const visiblePairs = () => {
    if (expanded() || !shouldCollapse()) return paired()
    const changed = paired().filter(
      (row) => row.left?.kind === "remove" || row.right?.kind === "add",
    )
    return (changed.length > 0 ? changed : paired()).slice(0, COLLAPSED_ROWS)
  }
  const hiddenLines = () =>
    rows().length -
    (split()
      ? new Set(visiblePairs().flatMap((row) => [row.left, row.right, row.meta].filter(Boolean)))
          .size
      : visibleRows().length)
  const background = (row: DiffRow) => {
    if (row.kind === "add") return theme.diffAddedBg
    if (row.kind === "remove") return theme.diffRemovedBg
    if (row.kind === "hunk") return theme.panelAlt
    return undefined
  }
  const signColor = (row: DiffRow) => {
    if (row.kind === "add") return theme.success
    if (row.kind === "remove") return theme.error
    return theme.dim
  }
  const sign = (row: DiffRow) => {
    if (row.kind === "add") return "+"
    if (row.kind === "remove") return "-"
    return " "
  }
  const cell = (row: DiffRow | undefined, side: "left" | "right") => (
    <box
      width="50%"
      minWidth={0}
      flexShrink={1}
      paddingX={1}
      backgroundColor={row ? background(row) : theme.panel}
    >
      <text wrapMode="word">
        <span
          style={{ fg: theme.dim }}
        >{`${String((side === "left" ? row?.oldNumber : row?.newNumber) ?? "").padStart(gutter())} `}</span>
        <span style={{ fg: row ? signColor(row) : theme.dim }}>{`${row ? sign(row) : " "} `}</span>
        <For each={highlightLine(row?.text || " ", filetype())}>
          {(segment) => (
            <span
              style={{
                fg: prismColor(theme, segment.kind),
              }}
            >
              {segment.text}
            </span>
          )}
        </For>
      </text>
    </box>
  )

  return (
    <Show when={props.patch.trim().length > 0}>
      <box
        ref={(node) => {
          root = node
        }}
        onSizeChange={() => {
          if (root) setLayoutInset(dimensions().width - root.width + (props.embedded ? 2 : 3))
        }}
        flexDirection="column"
        width="100%"
        backgroundColor={theme.panel}
        paddingX={1}
        marginTop={props.embedded ? 1 : 0}
        marginBottom={props.embedded ? 0 : 1}
        onMouseDown={(event) => {
          if (event.button === 0) down = { x: event.x, y: event.y }
        }}
        onMouseUp={(event) => {
          if (click(event)) {
            event.stopPropagation()
            if (props.onToggle) props.onToggle()
            else setExpanded((value) => !value)
          }
          down = null
        }}
      >
        <box flexDirection="row" gap={1} backgroundColor={theme.panelAlt} paddingX={1}>
          <text fg={theme.text} wrapMode="none" flexGrow={1} minWidth={0}>
            {clipCells(
              props.embedded ? "Changes" : (props.path ?? "Changes"),
              Math.max(1, contentWidth() - 36),
              true,
            )}
          </text>
          <text fg={theme.success} wrapMode="none">{`+${counts().added}`}</text>
          <text fg={theme.error} wrapMode="none">{`-${counts().removed}`}</text>
          <text
            fg={theme.muted}
            wrapMode="none"
            flexShrink={0}
            onMouseDown={(event) => {
              event.stopPropagation()
              modeDown = event.button === 0 ? { x: event.x, y: event.y } : undefined
            }}
            onMouseUp={(event) => {
              event.stopPropagation()
              const start = modeDown
              modeDown = undefined
              if (
                start &&
                event.button === 0 &&
                Math.abs(start.x - event.x) <= 1 &&
                Math.abs(start.y - event.y) <= 1
              )
                setMode((value) => nextDiffMode(value))
            }}
          >
            {`${split() ? "split" : "unified"}${contentWidth() >= 55 ? ` · ${mode()}` : ""}`}
          </text>
          <Show when={contentWidth() >= 48}>
            <CopyControl source={() => props.patch} label="copy" />
          </Show>
        </box>
        <Show when={hasNavigation()}>
          <box
            id={`hunk-nav-${anchorPrefix}`}
            flexDirection="row"
            gap={1}
            paddingX={1}
            focusable
            onKeyDown={(event) => {
              if (event.sequence !== "[" && event.sequence !== "]") return
              event.stopPropagation()
              moveHunk(event.sequence === "[" ? -1 : 1)
            }}
          >
            <text
              fg={theme.muted}
              wrapMode="none"
            >{`Hunk ${activeHunk() + 1}/${hunks().length}`}</text>
            <For each={[-1, 1]}>
              {(offset) => (
                <text
                  fg={theme.accent}
                  wrapMode="none"
                  onMouseDown={(event) => event.stopPropagation()}
                  onMouseUp={(event) => {
                    event.stopPropagation()
                    if (event.button !== 0) return
                    root?.findDescendantById(`hunk-nav-${anchorPrefix}`)?.focus()
                    moveHunk(offset)
                  }}
                >
                  {offset < 0 ? "[ prev" : "] next"}
                </text>
              )}
            </For>
          </box>
        </Show>
        <Show when={split()}>
          <box flexDirection="row" backgroundColor={theme.panelAlt}>
            <text width="50%" fg={theme.muted}>
              {"  Before"}
            </text>
            <text width="50%" fg={theme.muted}>
              {"  After"}
            </text>
          </box>
        </Show>
        <Show
          when={split()}
          fallback={
            <Index each={visibleRows()}>
              {(value) => {
                const row = () => value()
                return (
                  <Show
                    when={
                      row().kind === "add" || row().kind === "remove" || row().kind === "context"
                    }
                    fallback={
                      <box
                        id={hunkId(row())}
                        width="100%"
                        paddingX={1}
                        backgroundColor={background(row())}
                      >
                        <text fg={row().kind === "hunk" ? theme.muted : theme.dim} wrapMode="word">
                          {row().text || " "}
                        </text>
                      </box>
                    }
                  >
                    <box
                      flexDirection="row"
                      width="100%"
                      paddingX={1}
                      backgroundColor={background(row())}
                    >
                      <text wrapMode="word">
                        <span style={{ fg: theme.dim }}>
                          {`${String(row().oldNumber ?? "").padStart(gutter())} ${String(row().newNumber ?? "").padStart(gutter())} `}
                        </span>
                        <span style={{ fg: signColor(row()) }}>{`${sign(row())} `}</span>
                        <For each={highlightLine(row().text || " ", filetype())}>
                          {(segment) => (
                            <span
                              style={{
                                fg: prismColor(theme, segment.kind),
                              }}
                            >
                              {segment.text}
                            </span>
                          )}
                        </For>
                      </text>
                    </box>
                  </Show>
                )
              }}
            </Index>
          }
        >
          <Index each={visiblePairs()}>
            {(row) => (
              <Show
                when={!row().meta}
                fallback={
                  <text
                    id={hunkId(row().meta)}
                    fg={theme.muted}
                    bg={theme.panelAlt}
                    wrapMode="word"
                  >
                    {row().meta?.text}
                  </text>
                }
              >
                <box flexDirection="row" width="100%" alignItems="stretch">
                  {cell(row().left, "left")}
                  {cell(row().right, "right")}
                </box>
              </Show>
            )}
          </Index>
        </Show>
        <Show when={props.disclosure !== false && shouldCollapse()}>
          <text fg={theme.dim} wrapMode="none">
            {expanded()
              ? `… click to collapse (${rows().length} lines)`
              : `… ${hiddenLines()} more lines · click to expand`}
          </text>
        </Show>
      </box>
    </Show>
  )
}
