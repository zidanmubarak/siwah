import { type BoxRenderable, TextAttributes } from "@opentui/core"
import { createEffect, createMemo, createSignal, For, Index, Show } from "solid-js"
import { taskProgress } from "../flow"
import type { TodoItem } from "../state"
import { clipCells } from "../util"
import { useDimensions, useStore, useTheme } from "./context"

const statusSymbol: Record<string, string> = {
  pending: "○",
  in_progress: "◐",
  done: "✓",
  blocked: "!",
}

/** Zen Flow: a single dock row by default; the same rows are used inside Zen Float. */
export function TodoPanel(props: { embedded?: boolean } = {}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const [expanded, setExpanded] = createSignal(false)
  const [filter, setFilter] = createSignal<"all" | "active" | "done">("all")
  const filtered = createMemo(() =>
    store
      .todos()
      .filter(
        (item) =>
          filter() === "all" ||
          (filter() === "done" ? item.status === "done" : item.status !== "done"),
      ),
  )
  const [measuredWidth, setMeasuredWidth] = createSignal(0)
  let root: BoxRenderable | undefined
  const width = () =>
    Math.max(
      1,
      (measuredWidth() ||
        (props.embedded ? Math.min(60, dimensions().width - 4) : dimensions().width - 4)) - 2,
    )
  const progress = createMemo(() => taskProgress(store.todos()))
  const active = () => store.todos().find((item) => item.status === "in_progress")
  const blocked = () => store.todos().find((item) => item.status === "blocked")
  const enabled = () =>
    props.embedded
      ? store.dialog()?.type === "todos"
      : !store.dialog() && !store.permission() && !store.question()
  const canExpand = () => dimensions().height >= 24
  const openFull = () => {
    if (enabled() && !props.embedded) store.openDialog({ type: "todos" })
  }
  const toggle = () => {
    if (!enabled() || props.embedded) return
    if (!canExpand()) openFull()
    else setExpanded((value) => !value)
  }
  createEffect(() => {
    store.session()?.id
    setExpanded(false)
    setFilter("all")
  })
  const showRows = () => expanded() && canExpand()
  const listRows = () =>
    Math.max(1, Math.min(store.todos().length, 6, Math.floor(dimensions().height / 5)))
  const hiddenTasks = () => Math.max(0, store.todos().length - listRows())
  const showMoreCue = () => !props.embedded && showRows() && hiddenTasks() > 0
  const heading = () =>
    `${props.embedded ? "" : showRows() ? "▾ tasks " : "▸ tasks "}${progress().done}/${progress().total} · ${progress().percent}%`
  const blockedLabel = () =>
    progress().blocked
      ? width() < 40
        ? `!${progress().blocked}`
        : `! ${progress().blocked} blocked`
      : ""
  const showMeter = () => width() >= 60
  const showFullLink = () => !props.embedded && width() >= 46
  const detailBudget = () =>
    Math.max(
      0,
      width() -
        Bun.stringWidth(heading()) -
        (showMeter() ? 11 : 0) -
        (showFullLink() ? 7 : 0) -
        (blockedLabel() ? Bun.stringWidth(blockedLabel()) + 1 : 0) -
        1,
    )
  const current = () => {
    const item = active() ?? blocked()
    if (!item)
      return progress().total && progress().done === progress().total ? "✓ All tasks completed" : ""
    return `${statusSymbol[item.status]} ${item.content.replace(/\s+/g, " ").trim()}${progress().active > 1 && item.status === "in_progress" ? ` (+${progress().active - 1})` : ""}`
  }
  return (
    <box
      id="todo-panel"
      width="100%"
      flexShrink={0}
      minWidth={0}
      ref={(node) => {
        root = node
      }}
      onSizeChange={() => {
        if (root) setMeasuredWidth(root.width)
      }}
      backgroundColor={theme.panel}
      flexDirection="column"
      paddingX={1}
    >
      <box
        id="todo-dock-header"
        flexDirection="row"
        width="100%"
        height={1}
        minWidth={0}
        gap={1}
        flexShrink={0}
        onMouseDown={
          props.embedded
            ? undefined
            : (event) => {
                event.stopPropagation()
                if (event.button === 0) toggle()
              }
        }
      >
        <text
          id="task-flow-toggle"
          fg={
            progress().done === progress().total && progress().total > 0
              ? theme.success
              : theme.accent
          }
          attributes={TextAttributes.BOLD}
          wrapMode="none"
          flexShrink={0}
          onMouseDown={
            props.embedded
              ? undefined
              : (event) => {
                  event.stopPropagation()
                  if (event.button === 0) toggle()
                }
          }
        >
          {clipCells(heading(), width())}
        </text>
        <Show when={showMeter()}>
          <text wrapMode="none" flexShrink={0}>
            <span style={{ fg: theme.accent }}>{"█".repeat(progress().filled)}</span>
            <span style={{ fg: theme.border }}>
              {"░".repeat(progress().count - progress().filled)}
            </span>
          </text>
        </Show>
        <Show when={blockedLabel()}>
          <text fg={theme.error} wrapMode="none" flexShrink={1} minWidth={0}>
            {blockedLabel()}
          </text>
        </Show>
        <Show when={!props.embedded && detailBudget() > 3}>
          <text
            fg={active() ? theme.accent : blocked() ? theme.error : theme.muted}
            wrapMode="none"
            flexGrow={1}
            minWidth={0}
          >
            {clipCells(current(), detailBudget())}
          </text>
        </Show>
        <Show when={showFullLink()}>
          <text
            id="task-flow-full"
            fg={theme.muted}
            wrapMode="none"
            flexShrink={0}
            onMouseDown={(event) => {
              event.stopPropagation()
              if (event.button === 0) openFull()
            }}
          >
            /todos
          </text>
        </Show>
      </box>
      <Show when={props.embedded || showRows()}>
        <Show when={progress().total > 0} fallback={<text fg={theme.muted}>No active plan</text>}>
          <Show when={props.embedded && width() >= 24}>
            <box flexDirection="row" gap={1} height={1}>
              <For each={["all", "active", "done"] as const}>
                {(value) => (
                  <text
                    fg={filter() === value ? theme.accent : theme.muted}
                    bg={filter() === value ? theme.selection : undefined}
                    wrapMode="none"
                    onMouseDown={(event) => {
                      event.stopPropagation()
                      if (event.button === 0 && enabled()) setFilter(value)
                    }}
                  >
                    {` ${value} `}
                  </text>
                )}
              </For>
            </box>
          </Show>
          <Show
            when={!props.embedded}
            fallback={
              <Show
                when={filtered().length > 0}
                fallback={<text fg={theme.muted}>No matching tasks</text>}
              >
                <TaskRows items={filtered()} />
              </Show>
            }
          >
            <scrollbox
              id="todo-list"
              width="100%"
              height={listRows()}
              flexShrink={0}
              scrollY
              scrollX={false}
              stickyScroll={false}
              scrollbarOptions={{ visible: false }}
              verticalScrollbarOptions={{ visible: false }}
            >
              <TaskRows items={store.todos()} />
            </scrollbox>
            <Show when={showMoreCue()}>
              <text id="todo-more" fg={theme.muted} wrapMode="none" flexShrink={0}>
                {clipCells(`+${hiddenTasks()} more · scroll`, width())}
              </text>
            </Show>
          </Show>
          <Show when={props.embedded}>
            <text
              fg={theme.muted}
              wrapMode="word"
            >{`${progress().done} completed · ${progress().active} in progress · ${progress().pending} pending · ${progress().blocked} blocked`}</text>
          </Show>
        </Show>
      </Show>
    </box>
  )
}

function TaskRows(props: { items: TodoItem[] }) {
  const theme = useTheme()
  return (
    <box flexDirection="column" width="100%" minWidth={0} flexShrink={0}>
      <Index each={props.items}>
        {(item) => (
          <box
            id={`task-row-${item().id}`}
            flexDirection="row"
            width="100%"
            minWidth={0}
            flexShrink={0}
            gap={1}
            backgroundColor={
              item().status === "in_progress"
                ? theme.selection
                : item().status === "blocked"
                  ? theme.panelAlt
                  : theme.panel
            }
          >
            <text
              fg={
                item().status === "done"
                  ? theme.success
                  : item().status === "blocked"
                    ? theme.error
                    : item().status === "in_progress"
                      ? theme.accent
                      : theme.dim
              }
              width={1}
              flexShrink={0}
              wrapMode="none"
            >
              {statusSymbol[item().status] ?? "○"}
            </text>
            <text
              fg={
                item().status === "done"
                  ? theme.dim
                  : item().status === "in_progress"
                    ? theme.accent
                    : theme.text
              }
              wrapMode="word"
              flexGrow={1}
              minWidth={0}
            >
              {item().content.replace(/\s+/g, " ").trim() || " "}
            </text>
          </box>
        )}
      </Index>
    </box>
  )
}
