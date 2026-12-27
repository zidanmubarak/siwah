import { type BoxRenderable, type MouseEvent, ScrollBoxRenderable } from "@opentui/core"
import { createMemo, createSignal, createUniqueId, For, Index, Show } from "solid-js"
import { clipCells, fileType } from "../util"
import { CopyControl } from "./CodeBlock"
import { useDimensions, useTheme } from "./context"
import { type DiffMode, diffLayout, diffModeLabel, nextDiffMode, prismColor } from "./prism"
import { highlightLine } from "./syntax"

export type DiffRow = {
  kind: "add" | "remove" | "context" | "hunk" | "meta"
  text: string
  oldNumber: number | null
  newNumber: number | null
  file?: string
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

export const MAX_DIFF_ROWS = 600
const COLLAPSED_ROWS = 2

function gitDiffPath(line: string): string | undefined {
  const match = /^diff --git "?a\/(.+?)"?\s+"?b\/(.+?)"?$/.exec(line)
  return match?.[2]
}

function isGitMetadata(line: string): boolean {
  return (
    line.startsWith("index ") ||
    line.startsWith("new file mode ") ||
    line.startsWith("deleted file mode ") ||
    line.startsWith("old mode ") ||
    line.startsWith("new mode ") ||
    line.startsWith("similarity index ") ||
    line.startsWith("dissimilarity index ") ||
    line.startsWith("rename from ") ||
    line.startsWith("rename to ") ||
    line.startsWith("copy from ") ||
    line.startsWith("copy to ")
  )
}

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
    if (raw.startsWith("diff --git ")) {
      inHunk = false
      const file = gitDiffPath(raw)
      if (file) {
        rows.push({
          kind: "meta",
          text: `── ${file} ──`,
          oldNumber: null,
          newNumber: null,
          file,
        })
      }
      continue
    }
    if (!inHunk && (raw.startsWith("--- ") || raw.startsWith("+++ "))) continue
    if (!inHunk && isGitMetadata(raw)) continue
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
  const rows = createMemo(() => {
    const all = parsed()
    if (all.length <= MAX_DIFF_ROWS) return all
    return [
      ...all.slice(0, MAX_DIFF_ROWS),
      {
        kind: "meta" as const,
        text: `… truncated at ${MAX_DIFF_ROWS} lines (${all.length - MAX_DIFF_ROWS} more lines hidden)`,
        oldNumber: null,
        newNumber: null,
      },
    ]
  })
  const counts = createMemo(() => {
    let added = 0
    let removed = 0
    for (const row of rows()) {
      if (row.kind === "add") added += 1
      if (row.kind === "remove") removed += 1
    }
    return { added, removed }
  })
  const gutter = createMemo(() =>
    rows().reduce(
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
  const background = (row: DiffRow | undefined) => {
    if (!row) return theme.panel
    if (row.kind === "add") return theme.diffAddedBg
    if (row.kind === "remove") return theme.diffRemovedBg
    if (row.kind === "hunk" || row.kind === "meta") return theme.diffHunkBg
    return undefined
  }
  const messageColor = (row: DiffRow) =>
    row.kind === "hunk" ? theme.diffHunkText : theme.diffMetaText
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
  const modeLabel = () => diffModeLabel(mode(), dimensions().width, contentWidth())
  const showCopy = () => contentWidth() >= 48
  const titleWidth = () => {
    const chrome =
      `+${counts().added}`.length +
      `-${counts().removed}`.length +
      modeLabel().length +
      (showCopy() ? 4 : 0) +
      (showCopy() ? 4 : 3)
    return Math.max(1, contentWidth() - chrome - 1)
  }
  const NumberCell = (props: { row: DiffRow | undefined; side: "left" | "right" }) => (
    <text fg={theme.dim} width={gutter() + 1} flexShrink={0} wrapMode="none">
      {`${String((props.side === "left" ? props.row?.oldNumber : props.row?.newNumber) ?? "").padStart(gutter())} `}
    </text>
  )
  const SignCell = (props: { row: DiffRow | undefined }) => (
    <text
      fg={props.row ? signColor(props.row) : theme.dim}
      width={2}
      flexShrink={0}
      wrapMode="none"
    >
      {`${props.row ? sign(props.row) : " "} `}
    </text>
  )
  const DiffCode = (props: { row: DiffRow | undefined }) => (
    <text flexGrow={1} minWidth={0} wrapMode="word">
      <For each={highlightLine(props.row?.text || " ", filetype())}>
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
  )
  const UnifiedRow = (props: { row: DiffRow }) => (
    <box flexDirection="row" width="100%" paddingX={1} backgroundColor={background(props.row)}>
      <NumberCell row={props.row} side="left" />
      <NumberCell row={props.row} side="right" />
      <SignCell row={props.row} />
      <DiffCode row={props.row} />
    </box>
  )
  const SplitCell = (props: { row: DiffRow | undefined; side: "left" | "right" }) => (
    <box
      width="50%"
      minWidth={0}
      flexShrink={1}
      flexDirection="row"
      paddingX={1}
      backgroundColor={background(props.row)}
    >
      <NumberCell row={props.row} side={props.side} />
      <SignCell row={props.row} />
      <DiffCode row={props.row} />
    </box>
  )
  const MetaRow = (props: { row: DiffRow | undefined; id?: string }) => (
    <box
      id={props.id}
      width="100%"
      minWidth={0}
      paddingX={1}
      backgroundColor={background(props.row)}
    >
      <text fg={props.row ? messageColor(props.row) : theme.dim} wrapMode="word">
        {props.row?.text || " "}
      </text>
    </box>
  )
  const SplitHeader = (props: { label: string }) => (
    <box flexDirection="row" width="50%" minWidth={0} flexShrink={1} paddingX={1}>
      <text width={gutter() + 1} flexShrink={0} wrapMode="none">
        {" ".repeat(gutter() + 1)}
      </text>
      <text width={2} flexShrink={0} wrapMode="none">
        {"  "}
      </text>
      <text fg={theme.muted} wrapMode="none">
        {props.label}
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
            {clipCells(props.embedded ? "Changes" : (props.path ?? "Changes"), titleWidth(), true)}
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
            {modeLabel()}
          </text>
          <Show when={showCopy()}>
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
          <box flexDirection="row" width="100%" backgroundColor={theme.panelAlt}>
            <SplitHeader label="Before" />
            <SplitHeader label="After" />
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
                    fallback={<MetaRow id={hunkId(row())} row={row()} />}
                  >
                    <UnifiedRow row={row()} />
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
                fallback={<MetaRow id={hunkId(row().meta)} row={row().meta} />}
              >
                <box flexDirection="row" width="100%" alignItems="stretch">
                  <SplitCell row={row().left} side="left" />
                  <SplitCell row={row().right} side="right" />
                </box>
              </Show>
            )}
          </Index>
        </Show>
        <Show when={props.disclosure !== false && shouldCollapse()}>
          <box width="100%" minWidth={0} paddingX={1}>
            <text fg={theme.dim} wrapMode="none">
              {expanded()
                ? `… click to collapse (${rows().length} lines)`
                : `… ${hiddenLines()} more lines · click to expand`}
            </text>
          </box>
        </Show>
      </box>
    </Show>
  )
}
