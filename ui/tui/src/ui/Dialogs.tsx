import { homedir } from "node:os"
import { join } from "node:path"
import { useKeyboard, usePaste, useRenderer } from "@opentui/solid"
import type { JSX } from "solid-js"
import {
  createEffect,
  createMemo,
  createResource,
  createSignal,
  For,
  Show,
  untrack,
} from "solid-js"
import {
  ApiError,
  type ChatGPTAccount,
  type Checkpoint,
  type ContextBreakdown,
  type MessageAttachment,
  type Session,
  type TaskOutput,
  type TaskView,
} from "../api/client"
import { fuzzyMatch, helpText } from "../commands"
import type { DialogState, Effort, UiMessage } from "../state"
import { sanitizeTerminalText } from "../terminalText"
import { availableThemesFor, overlaySurface, resolveTheme, type ThemeName } from "../theme"
import {
  clipCells,
  ellipsis,
  formatTokens,
  maskedSecret,
  projectName,
  relativeTime,
  windowStart,
} from "../util"
import { ActorTranscriptDialog } from "./ActorTranscriptDialog"
import { BuddyDialog } from "./Buddy"
import {
  checkpointCaption,
  checkpointForTurn,
  isTurnCheckpoint,
  localCheckpointTime,
} from "./checkpointLabels"
import { useDimensions, useLayout, useStore, useTheme } from "./context"
import { DiffView } from "./DiffView"
import { DockPalette } from "./DockPalette"
import { ExportDialog } from "./ExportDialog"
import { effortLevel, floatBounds } from "./float"
import { Modal } from "./Modal"
import { Pulse } from "./Motion"
import { NextTasksDialog } from "./NextTasksDialog"
import { contextPulse } from "./pulse"
import { MetricRow, Notice, SectionLabel } from "./Surface"
import { TodoPanel } from "./TodoPanel"

function ChangesDialog(props: {
  scope: "turn" | "workspace"
  checkpointId?: string
  onClose: () => void
}) {
  const store = useStore()
  const theme = useTheme()
  const [selected, setSelected] = createSignal<string | null>(null)
  const [data, { refetch }] = createResource(
    () => props.scope,
    (scope) => store.reviewChanges(scope, props.checkpointId).catch(() => null),
  )
  const current = () => data()?.files.find((file) => file.path === selected())
  const [detail] = createResource(current, (file) =>
    store
      .reviewChanges(
        props.scope,
        data()?.base ?? props.checkpointId,
        file.path,
        data()?.end ?? undefined,
      )
      .then((response) => response?.files.find((item) => item.path === file.path) ?? null)
      .catch(() => null),
  )
  const [choosing, setChoosing] = createSignal(false)
  const [hunks, setHunks] = createSignal<string[]>([])
  const [preview, setPreview] = createSignal<{
    hunk: number | null
    patch: string
    token: string
  } | null>(null)
  const [busy, setBusy] = createSignal(false)
  const [error, setError] = createSignal("")
  const [applied, setApplied] = createSignal(false)
  const canUndo = () => {
    const file = current()
    return (
      props.scope === "turn" &&
      store.session()?.mode !== "plan" &&
      !store.running() &&
      Boolean(data()?.base && data()?.end && file && ["A", "D", "M"].includes(file.status))
    )
  }
  const runUndo = async (action: "choices" | "preview" | "apply", hunk: number | null = null) => {
    const result = data()
    const file = current()
    if (!result?.base || !result.end || !file || busy()) return
    const token = action === "apply" ? preview()?.token : undefined
    if (action === "apply" && !token) return
    setBusy(true)
    setError("")
    setApplied(false)
    try {
      const response = await store.selectedUndo(
        action,
        result.base,
        result.end,
        file.path,
        hunk,
        token,
      )
      if (!response) return
      if (action === "choices") {
        setHunks(response.hunks ?? [])
        setChoosing(true)
      } else if (action === "preview" && response.patch && response.token) {
        setChoosing(false)
        setPreview({ hunk, patch: response.patch, token: response.token })
      } else if (action === "apply" && response.checkpoint_id) {
        setPreview(null)
        setChoosing(false)
        await refetch()
        if (!current()) {
          setSelected(null)
          store.notify("File restored; removed from changes", "success")
        } else {
          setApplied(true)
        }
      }
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e)
      setError(message)
      if (action === "preview") {
        setChoosing(false)
      } else if (action === "apply") {
        setPreview(null)
      }
    } finally {
      setBusy(false)
    }
  }
  const backToFiles = () => {
    if (!busy()) setSelected(null)
  }
  const backToChoices = () => {
    if (!busy()) {
      setPreview(null)
      setChoosing(true)
    }
  }
  useKeyboard((key) => {
    if (key.ctrl || key.meta || busy()) return
    const reviewed = preview()
    if (reviewed && key.name === "return") {
      key.stopPropagation()
      void runUndo("apply", reviewed.hunk)
    } else if (key.name === "u" && !choosing() && !reviewed && canUndo()) {
      key.stopPropagation()
      void runUndo("choices")
    }
  })
  const title = () =>
    props.scope === "workspace"
      ? "workspace changes"
      : props.checkpointId
        ? "turn changes"
        : "latest turn changes"
  return (
    <Show
      when={current()}
      fallback={
        <Show
          when={!data.loading && data()?.available && (data()?.files.length ?? 0) > 0}
          fallback={
            <>
              <Modal title={title()} width={76} height={7}>
                <text fg={theme.muted}>
                  {data.loading
                    ? "Loading changes..."
                    : data()?.available
                      ? "No visible changes."
                      : "Changes are unavailable."}
                </text>
              </Modal>
              <EscapeHint onClose={props.onClose} />
            </>
          }
        >
          <ListDialog
            title={`${title()}${data()?.truncated ? " - limited to 100 files" : ""}`}
            searchable
            items={(data()?.files ?? []).map((file) => ({
              label: `${file.status}  ${file.path}`,
              detail: file.old_path ? `from ${file.old_path}` : "",
              value: file.path,
            }))}
            onSelect={(path) => {
              setError("")
              setApplied(false)
              setSelected(path)
            }}
            onClose={props.onClose}
          />
        </Show>
      }
    >
      {(file) => (
        <Show
          when={!choosing()}
          fallback={
            <ListDialog
              title={`select change - ${file().path}`}
              items={[
                { label: "Entire file", detail: "Requires an unchanged file", value: "file" },
                ...hunks().map((header, index) => ({
                  label: `Hunk ${index + 1}`,
                  detail: header,
                  value: String(index),
                })),
              ]}
              onSelect={(value) => void runUndo("preview", value === "file" ? null : Number(value))}
              onClose={() => {
                if (!busy()) setChoosing(false)
              }}
              hint="Enter: preview inverse change"
            />
          }
        >
          <Show
            when={preview()}
            fallback={
              <>
                <Modal
                  title={file().path}
                  width={118}
                  height={28}
                  escapeCloses={false}
                  onDismiss={backToFiles}
                >
                  <text fg={theme.dim}>Esc back to changes</text>
                  <Show when={canUndo()}>
                    <text fg={theme.accent} onMouseDown={() => void runUndo("choices")}>
                      {busy() ? "Preparing undo..." : "u  Undo file or hunk"}
                    </text>
                  </Show>
                  <Show when={error()}>
                    <text fg={theme.error}>{error()}</text>
                  </Show>
                  <Show when={applied()}>
                    <text fg={theme.success}>
                      Selected change undone. A backup checkpoint was saved.
                    </text>
                  </Show>
                  <Show
                    when={!detail.loading && detail()?.patch}
                    fallback={
                      <text fg={theme.muted}>
                        {detail.loading
                          ? "Loading patch..."
                          : "No text patch available for this file."}
                      </text>
                    }
                  >
                    <DiffView
                      patch={detail()?.patch ?? ""}
                      path={file().path}
                      expanded
                      disclosure={false}
                    />
                  </Show>
                  <Show when={!detail.loading && detail()?.truncated}>
                    <text fg={theme.warning}>Patch truncated.</text>
                  </Show>
                </Modal>
                <EscapeHint onClose={backToFiles} />
              </>
            }
          >
            {(reviewed) => (
              <>
                <Modal
                  title={`confirm undo - ${file().path}`}
                  width={118}
                  height={28}
                  escapeCloses={false}
                  onDismiss={backToChoices}
                >
                  <text
                    fg={theme.warning}
                    onMouseDown={() => void runUndo("apply", reviewed().hunk)}
                  >
                    {busy() ? "Undoing..." : "Enter: apply this inverse change - Esc: back"}
                  </text>
                  <Show
                    when={reviewed().patch.startsWith("--- ")}
                    fallback={<text fg={theme.text}>{reviewed().patch}</text>}
                  >
                    <DiffView
                      patch={reviewed().patch}
                      path={file().path}
                      expanded
                      disclosure={false}
                    />
                  </Show>
                </Modal>
                <EscapeHint onClose={backToChoices} />
              </>
            )}
          </Show>
        </Show>
      )}
    </Show>
  )
}

function TimingDialog(props: { onClose: () => void }) {
  const store = useStore()
  const [timing] = createResource(() => store.latestTiming().catch(() => null))
  const phases = [
    ["total", "Total elapsed"],
    ["model", "Model and provider retries"],
    ["permission", "Waiting for permission"],
    ["tool", "Tool work"],
    ["verifier", "Verification"],
    ["checkpoint", "Checkpoints"],
    ["hook", "Hooks"],
    ["other", "Other session work"],
  ] as const
  const seconds = (ms: number) => `${(ms / 1000).toFixed(2)} s`
  return (
    <Modal title="latest task timing" width={68} height={16}>
      <Show
        when={timing()}
        fallback={
          <text>
            {timing.loading ? "Loading timing..." : "No timing recorded for this session."}
          </text>
        }
      >
        {(data) => (
          <For each={phases}>
            {([key, label]) => (
              <MetricRow label={label} value={seconds(data().durations[key] ?? 0)} />
            )}
          </For>
        )}
      </Show>
      <EscapeHint onClose={props.onClose} />
    </Modal>
  )
}

type RestorePromptProps = {
  canRestorePrompt: () => boolean
  onRestorePrompt: (text: string, attachments: MessageAttachment[]) => void
}

function PendingDialog(props: RestorePromptProps & { onClose: () => void }) {
  const store = useStore()
  const [selected, setSelected] = createSignal<string | null>(null)
  const [busy, setBusy] = createSignal(false)
  const corrections = () => store.messages().filter((message) => message.unapplied)
  const correction = () => corrections().find((entry) => entry.id === selected())
  const queued = () => store.queuedPrompts().find((entry) => entry.id === selected())
  const preview = () => {
    const item = queued()
    return (
      correction()?.content ??
      ([item?.blockedReason, item?.text].filter(Boolean).join(" · ") || "Image message")
    )
  }
  const back = () => {
    if (!busy()) setSelected(null)
  }
  const perform = async (action: string) => {
    if (busy()) return
    const note = correction()
    const item = queued()
    if (action === "edit" && !props.canRestorePrompt()) {
      store.notify("Clear or send the current draft before restoring a prompt.", "warning")
      return
    }
    setBusy(true)
    try {
      if (note) {
        if (action === "retry") {
          if (await store.sendPrompt(note.content)) {
            await store.resolveCorrection(note.id)
            props.onClose()
          }
        } else if (await store.resolveCorrection(note.id)) {
          props.onClose()
          props.onRestorePrompt(note.content, [])
        }
      } else if (item) {
        const removed = await store.removeQueuedPrompt(item.id)
        if (!removed) return
        if (action === "edit") {
          props.onClose()
          props.onRestorePrompt(removed.content, removed.attachments)
        } else {
          store.notify("Queued prompt cancelled", "info")
          setSelected(null)
        }
      }
    } finally {
      setBusy(false)
    }
  }
  return (
    <Show
      when={correction() || queued() || busy()}
      fallback={
        <ListDialog
          title="pending inputs"
          searchable
          items={[
            ...store
              .queuedPrompts()
              .filter((item) => item.id.startsWith("queued_"))
              .map((item, index) => ({
                label: `${item.blockedReason ? "Blocked" : "Queued"} ${index + 1}  ${item.text || "Image message"}`,
                detail: [
                  item.blockedReason,
                  item.text,
                  item.attachmentCount ? `${item.attachmentCount} attachment(s)` : "",
                ]
                  .filter(Boolean)
                  .join(" · "),
                value: item.id,
              })),
            ...corrections().map((item) => ({
              label: "Unapplied correction",
              detail: item.content,
              value: item.id,
            })),
          ]}
          onSelect={setSelected}
          onClose={props.onClose}
        />
      }
    >
      <ListDialog
        title={
          correction()
            ? "unapplied correction"
            : queued()?.blockedReason
              ? "blocked prompt"
              : "queued prompt"
        }
        items={[
          { label: "Return to editor", detail: preview(), value: "edit" },
          correction()
            ? {
                label: store.running() ? "Redirect active run" : "Send as follow-up",
                detail: preview(),
                value: "retry",
              }
            : { label: "Cancel queued prompt", detail: preview(), value: "cancel" },
        ]}
        onSelect={(action) => void perform(action)}
        onClose={back}
        onDismiss={back}
      />
    </Show>
  )
}

export function DialogHost(
  props: RestorePromptProps & {
    onCommand: (name: string) => void
    onHistory: (text: string) => void
    onBuddyHandoff: (brief: string) => void
    dockBottom?: number
    dockLeft?: number
    dockWidth?: number
  },
) {
  const store = useStore()
  const dialog = () => store.dialog()
  const theme = useTheme()
  const layout = useLayout()
  const next = () => layout === "next"
  const close = () => store.closeDialog()

  const content = (current: Exclude<DialogState, null>) => {
    switch (current.type) {
      case "palette":
        return (
          <DockPalette
            bottom={props.dockBottom}
            left={props.dockLeft}
            width={props.dockWidth}
            onSelect={(value) => {
              close()
              props.onCommand(value)
            }}
            onClose={close}
          />
        )
      case "effort":
        return <EffortDialog onClose={close} />
      case "theme":
        return <ThemeDialog onClose={close} />
      case "restart":
        return <RestartDialog version={current.version} onClose={close} />
      case "update":
        return <UpdateDialog />
      case "models":
        return <ModelDialog onClose={close} />
      case "sessions":
        return <SessionDialog onClose={close} />
      case "tree":
        return <SessionTreeDialog onClose={close} />
      case "help":
        return (
          <>
            <Modal title="help" width={82} height={24}>
              <text fg={theme.text} wrapMode="word">
                {helpText}
              </text>
            </Modal>
            <EscapeHint onClose={close} />
          </>
        )
      case "cost":
        return <CostDialog onClose={close} />
      case "timing":
        return <TimingDialog onClose={close} />
      case "export":
        return <ExportDialog format={current.format} />
      case "pending":
        return <PendingDialog {...props} onClose={close} />
      case "find":
        return <TranscriptSearchDialog query={current.query} onClose={close} />
      case "permission-preview":
        return (
          <Modal title="permission request · read only" width={90} height={26}>
            <text fg={theme.text} wrapMode="word">
              {sanitizeTerminalText(current.preview)}
            </text>
          </Modal>
        )
      case "todos":
        return (
          <>
            <Modal title="tasks" width={64} height={24}>
              <TodoPanel embedded />
            </Modal>
            <EscapeHint onClose={close} />
          </>
        )
      case "doctor":
        return <DoctorDialog onClose={close} />
      case "changes":
        return (
          <ChangesDialog
            scope={current.scope}
            checkpointId={current.checkpointId}
            onClose={close}
          />
        )
      case "checkpoints":
        return <CheckpointsDialog onClose={close} />
      case "rewind":
        return (
          <RewindDialog
            checkpoint={current.checkpoint}
            steps={current.steps}
            label={current.label}
            onClose={close}
          />
        )
      case "turns":
        return <TurnsDialog onClose={close} />
      case "connect":
        return <ConnectDialog onClose={close} />
      case "skills":
        return <SkillsDialog onClose={close} />
      case "learned":
        return <LearnedDialog onClose={close} />
      case "mcp":
        return <McpDialog onClose={close} />
      case "agents":
        return <AgentsDialog onClose={close} />
      case "tasks":
        return next() ? <NextTasksDialog onClose={close} /> : <TasksDialog onClose={close} />
      case "buddy":
        return (
          <BuddyDialog
            question={current.question}
            onClose={close}
            onHandoff={props.onBuddyHandoff}
          />
        )
      case "context":
        return <ContextDialog onClose={close} />
      case "summary":
        return <BranchSummaryDialog onClose={close} />
      case "skill":
        return <SkillContentDialog name={current.name} onClose={close} />
      case "memory":
        return <MemoryDialog onClose={close} />
      case "history":
        return <HistoryDialog onClose={close} onPick={props.onHistory} />
      case "actor-transcript":
        return (
          <ActorTranscriptDialog
            sessionId={current.sessionId}
            title={current.title}
            onClose={close}
          />
        )
      default:
        return null
    }
  }

  const rendered = createMemo(() => {
    const value = dialog()
    return value ? untrack(() => content(value)) : null
  })
  return <>{rendered()}</>
}

type ListItem = { label: string; detail?: string; value: string; meter?: number }

function ListDialog(props: {
  title: string
  items: ListItem[]
  onSelect: (value: string) => void
  onClose: () => void
  onDismiss?: () => void
  hint?: string
  emptyLabel?: string
  retainSelection?: boolean
  initial?: number
  currentValue?: string
  searchable?: boolean
  initialQuery?: string
  searchItems?: (query: string) => ListItem[]
  preview?: (value: string) => JSX.Element
}) {
  const theme = useTheme()
  const dimensions = useDimensions()
  const contentWidth = () => floatBounds(dimensions().width, dimensions().height, 78).contentWidth
  const showDetail = () => contentWidth() >= 48
  const rowWidth = () =>
    Math.max(1, contentWidth() - 2 - (props.currentValue !== undefined ? 3 : 0))
  const labelWidth = () => (showDetail() ? Math.floor(rowWidth() * 0.46) : rowWidth())
  const detailWidth = () => Math.max(1, rowWidth() - labelWidth() - 1)
  const [selected, setSelected] = createSignal(props.initial ?? 0)
  const [query, setQuery] = createSignal(props.initialQuery ?? "")
  const rowBudget = () => Math.max(1, Math.min(10, dimensions().height - (props.preview ? 17 : 14)))
  const items = createMemo(() => {
    if (props.searchItems) return props.searchItems(query())
    if (!props.searchable || !query()) return props.items
    return props.items
      .map((item) => ({ item, score: fuzzyMatch(query(), `${item.label} ${item.value}`) }))
      .filter((entry) => entry.score >= 0)
      .sort((left, right) => right.score - left.score)
      .map((entry) => entry.item)
  })
  const updateQuery = (text: string) => {
    setQuery(text)
    setSelected(0)
  }
  const last = () => Math.max(0, items().length - 1)
  createEffect<{ items: ListItem[]; query: string }>(
    (previous) => {
      const current = { items: items(), query: query() }
      setSelected((index) => {
        const key = previous.items[index]?.value
        if (props.retainSelection && key && current.query === previous.query) {
          const retained = current.items.findIndex((item) => item.value === key)
          if (retained >= 0) return retained
        }
        return Math.min(index, Math.max(0, current.items.length - 1))
      })
      return current
    },
    { items: [], query: "" },
  )
  const visible = createMemo(() => {
    const start = windowStart(selected(), items().length, rowBudget())
    return items()
      .slice(start, start + rowBudget())
      .map((item, index) => ({ ...item, index: start + index }))
  })
  const windowed = () => items().length > rowBudget()
  const position = () => {
    const total = items().length
    if (!total) return ""
    if (!windowed()) return `${selected() + 1}/${total}`
    const start = windowStart(selected(), total, rowBudget())
    const end = Math.min(total, start + rowBudget())
    return `${selected() + 1}/${total} [${start + 1}-${end}]`
  }
  const controls = () => {
    const parts = [
      windowed() ? "↕ wheel" : "",
      "↑/↓ move",
      "PgUp/PgDn jump",
      "Enter select",
      "Esc close",
    ]
    return parts.filter(Boolean).join(" · ")
  }
  const moveSelection = (direction: -1 | 1, delta = 1) => {
    const step = Math.max(1, Math.abs(Math.round(delta)))
    setSelected((value) => Math.max(0, Math.min(last(), value + direction * step)))
  }
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    } else if (key.name === "up" || (!props.searchable && key.name === "k")) {
      key.stopPropagation()
      setSelected((value) => Math.max(0, value - 1))
    } else if (key.name === "down" || (!props.searchable && key.name === "j")) {
      key.stopPropagation()
      setSelected((value) => Math.min(last(), value + 1))
    } else if (key.name === "pageup") {
      key.stopPropagation()
      setSelected((value) => Math.max(0, value - 10))
    } else if (key.name === "pagedown") {
      key.stopPropagation()
      setSelected((value) => Math.min(last(), value + 10))
    } else if (key.name === "home") {
      key.stopPropagation()
      setSelected(0)
    } else if (key.name === "end") {
      key.stopPropagation()
      setSelected(last())
    } else if (key.name === "return" && items().length > 0) {
      key.stopPropagation()
      const item = items()[selected()]
      if (item) props.onSelect(item.value)
    } else if (props.searchable && (key.name === "backspace" || key.name === "delete")) {
      key.stopPropagation()
      updateQuery(query().slice(0, -1))
    } else if (props.searchable && !key.ctrl && !key.meta) {
      const text = key.sequence ?? ""
      if (
        text &&
        Array.from(text).every(
          (character) => character.charCodeAt(0) >= 32 && character.charCodeAt(0) !== 127,
        )
      ) {
        key.stopPropagation()
        updateQuery(query() + text)
      }
    }
  })
  usePaste((event) => {
    if (!props.searchable || event.metadata?.kind === "binary") return
    event.preventDefault()
    event.stopPropagation()
    updateQuery(query() + new TextDecoder().decode(event.bytes).replace(/[\r\n]/g, " "))
  })
  return (
    <Modal
      title={props.title}
      width={78}
      height={Math.max(10, Math.min(items().length, rowBudget()) + (props.preview ? 13 : 10))}
      scrollable={false}
      escapeCloses={props.onDismiss ? false : undefined}
      onClose={props.onClose}
      onDismiss={props.onDismiss}
    >
      <box
        id="list-dialog"
        flexDirection="column"
        flexGrow={1}
        minHeight={0}
        width="100%"
        onMouseScroll={(event) => {
          event.stopPropagation()
          const direction = event.scroll?.direction
          if (direction !== "up" && direction !== "down") return
          moveSelection(direction === "up" ? -1 : 1, event.scroll?.delta ?? 1)
        }}
      >
        <Show when={props.searchable} fallback={null}>
          <box
            flexDirection="row"
            backgroundColor={overlaySurface(theme, "panelAlt")}
            paddingX={1}
            gap={1}
            height={1}
          >
            <text fg={theme.accent}>⌕</text>
            <text fg={query() ? theme.text : theme.muted} wrapMode="none" flexGrow={1} minWidth={0}>
              {clipCells(
                query() || `Search ${props.title}…`,
                Math.max(1, contentWidth() - 4),
                Boolean(query()),
              )}
            </text>
          </box>
        </Show>
        <Show when={items().length === 0} fallback={null}>
          <text fg={theme.dim}>
            {props.emptyLabel ??
              (props.searchItems && !query().trim()
                ? "Type to search this transcript."
                : "No matching entries.")}
          </text>
        </Show>
        <For each={visible()}>
          {(item) => (
            <box
              flexDirection="row"
              gap={1}
              height={1}
              backgroundColor={item.index === selected() ? theme.selection : undefined}
              paddingX={1}
              onMouseDown={() => props.onSelect(item.value)}
            >
              <box width={labelWidth()} flexShrink={0}>
                <text fg={item.index === selected() ? theme.accent : theme.text} wrapMode="none">
                  {`${item.index === selected() ? "› " : "  "}${clipCells(item.label, Math.max(1, labelWidth() - 2))}`}
                </text>
              </box>
              <Show when={showDetail()}>
                <text
                  fg={item.index === selected() ? theme.accent : theme.muted}
                  wrapMode="none"
                  flexGrow={1}
                  minWidth={0}
                >
                  {item.meter !== undefined
                    ? clipCells("█".repeat(item.meter) + "░".repeat(6 - item.meter), detailWidth())
                    : clipCells(item.detail ?? "", detailWidth())}
                </text>
              </Show>
              <Show when={props.currentValue !== undefined}>
                <text fg={theme.success} width={2} flexShrink={0} wrapMode="none">
                  {item.value === props.currentValue ? "✓" : " "}
                </text>
              </Show>
            </box>
          )}
        </For>
        <box flexGrow={1} />
        <Show when={props.preview && items()[selected()]}>
          {(item) => props.preview?.(item().value)}
        </Show>
        <Show when={!showDetail() && items()[selected()]?.detail && dimensions().height >= 16}>
          <text fg={theme.muted} wrapMode="word">
            {clipCells(items()[selected()]?.detail ?? "", contentWidth() * 2 - 2)}
          </text>
        </Show>
        <text fg={theme.muted} wrapMode="word">
          {`${position() ? `${position()} · ` : ""}${props.hint ? `${props.hint} · ` : ""}${controls()}`}
        </text>
      </box>
    </Modal>
  )
}

function UpdateDialog() {
  const theme = useTheme()
  return (
    <Modal title="update siwah" width={62} height={9} escapeCloses={false}>
      <box flexDirection="column" gap={1}>
        <box flexDirection="row" gap={1}>
          <Pulse active color={theme.accentAlt} />
          <text fg={theme.text}>Checking, fetching, and rebuilding siwah…</text>
        </box>
        <text fg={theme.dim} wrapMode="word">
          Keep this window open. The restart prompt appears when the update finishes.
        </text>
      </box>
    </Modal>
  )
}

function RestartDialog(props: { version?: string; onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const renderer = useRenderer()
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      store.notify("Update installed; restart later with `siwah`", "info")
      props.onClose()
      return
    }
    if (key.name === "return") {
      key.stopPropagation()
      renderer.destroy()
      process.exit(75)
    }
  })
  return (
    <Modal title="restart siwah" width={64} height={10} escapeCloses={false}>
      <box flexDirection="column" gap={1}>
        <text fg={theme.success}>{`siwah ${props.version ?? "latest"} is installed.`}</text>
        <text fg={theme.text} wrapMode="word">
          The TUI and daemon need to restart to load the new code.
        </text>
        <text fg={theme.dim}>Enter restart now · Esc keep working, restart manually later</text>
      </box>
    </Modal>
  )
}

function ThemeDialog(props: { onClose: () => void }) {
  const store = useStore()
  const names = () => availableThemesFor(store.workspacePath())
  const items = () =>
    names().map((name) => ({
      label: name,
      detail: name === store.theme().name ? "current theme" : "select",
      value: name,
    }))
  return (
    <ListDialog
      title="theme"
      items={items()}
      currentValue={store.theme().name}
      initial={Math.max(0, names().indexOf(store.theme().name))}
      preview={(value) => <ThemePreview name={value} workspace={store.workspacePath()} />}
      onSelect={(value) => {
        store.setTheme(value as ThemeName)
        store.notify(`Theme: ${value}`, "info")
        props.onClose()
      }}
      onClose={props.onClose}
    />
  )
}

function ThemePreview(props: { name: string; workspace: string }) {
  const theme = createMemo(() => resolveTheme(props.name, undefined, props.workspace))
  return (
    <box backgroundColor={overlaySurface(theme(), "background")} paddingX={1}>
      <text fg={theme().text} bg={overlaySurface(theme(), "panelAlt")} wrapMode="none">
        › User message
      </text>
      <text fg={theme().text} wrapMode="none">
        Answer text
      </text>
      <text fg={theme().accent} bg={theme().panel} wrapMode="none">
        › Focused prompt
      </text>
      <box flexDirection="row" gap={2}>
        <text fg={theme().warning} wrapMode="none">
          ! Permission
        </text>
        <text fg={theme().success} bg={theme().diffAddedBg} wrapMode="none">
          + Added
        </text>
        <text fg={theme().error} wrapMode="none">
          × Failed
        </text>
      </box>
    </box>
  )
}

function EffortDialog(props: { onClose: () => void }) {
  const store = useStore()
  const options = () => store.effortOptions()
  const current = () => store.effort() ?? "off"
  const initial = () => Math.max(0, options().indexOf(current() as Effort))
  const items = () =>
    options().map((value) => ({
      label: value === "off" ? "provider default" : value,
      detail:
        value === "off"
          ? "let the provider choose"
          : `${store.currentModelInfo()?.name ?? store.currentModel()}`,
      meter: effortLevel(value) ?? undefined,
      value,
    }))
  return (
    <ListDialog
      title="reasoning effort"
      items={items()}
      currentValue={current()}
      initial={initial()}
      hint={`current: ${current()}`}
      onSelect={(value) => {
        props.onClose()
        void store.setEffort(value as Effort)
      }}
      onClose={props.onClose}
    />
  )
}

function ModelDialog(props: { onClose: () => void }) {
  const store = useStore()
  const items = createMemo(() => {
    const catalog = store.models()
    if (!catalog) return []
    return (catalog.providers ?? []).flatMap((provider) => {
      if (provider.error) {
        return [
          {
            label: `${provider.provider} · unavailable`,
            detail: provider.error,
            value: `error:${provider.provider}`,
          },
        ]
      }
      return (provider.models ?? []).map((model) => {
        const privacy = model.privacy ?? {}
        const training =
          privacy.training === true
            ? "trains"
            : privacy.training === false
              ? "no-train"
              : "privacy?"
        const retention =
          typeof privacy.retention_days === "number" ? ` ${privacy.retention_days}d` : ""
        const pricing = model.pricing && Object.keys(model.pricing).length > 0 ? "priced" : "price?"
        const tokens = (value: number | null | undefined) =>
          value === null || value === undefined ? "?" : formatTokens(value)
        return {
          label: model.id,
          detail: `${provider.provider} · ctx ${tokens(model.context_window)} · out ${tokens(model.max_output)} · tools ${model.supports_tools ? "yes" : "?"} · ${training}${retention} · ${pricing}`,
          value: `${provider.provider}/${model.id}`,
        }
      })
    })
  })
  return (
    <ListDialog
      title="models"
      searchable
      retainSelection
      items={items()}
      currentValue={store.currentModel()}
      initial={Math.max(
        0,
        items().findIndex((item) => item.value === store.currentModel()),
      )}
      hint={store.modelsLoading() ? "Loading model catalogs…" : undefined}
      emptyLabel={store.modelsLoading() ? "Waiting for providers…" : undefined}
      onSelect={(value) => {
        if (value.startsWith("error:")) {
          const provider = value.slice("error:".length)
          const error = store.models()?.providers?.find((item) => item.provider === provider)?.error
          store.notify(error ? `${provider}: ${error}` : `${provider} is unavailable`, "warning")
          return
        }
        void store.selectModel(value)
        props.onClose()
      }}
      onClose={props.onClose}
    />
  )
}

function SessionDialog(props: { onClose: () => void }) {
  const store = useStore()
  const [showAll, setShowAll] = createSignal(false)
  const sessions = () => (showAll() ? store.sessions() : store.projectSessions())
  const waiting = (session: Session) =>
    session.id === store.session()?.id
      ? Boolean(store.permission())
      : store.sessionRunning(session) && session.metadata?.waiting_permission === true
  const items = () => [
    { label: "+ new session", detail: "start in the current project", value: "__new__" },
    ...sessions().map((session) => ({
      label: session.title ?? session.id,
      detail: [
        waiting(session)
          ? "Waiting for permission"
          : store.sessionRunning(session)
            ? "Running"
            : "",
        relativeTime(session.updated_at),
        session.model,
        projectName(session.cwd),
      ]
        .filter(Boolean)
        .join(" · "),
      value: session.id,
    })),
  ]
  useKeyboard((key) => {
    if (key.name === "tab") {
      key.stopPropagation()
      setShowAll((value) => !value)
    }
  })
  const title = () =>
    showAll() ? "sessions · all projects" : `sessions · ${projectName(store.workspacePath())}`
  return (
    <ListDialog
      title={title()}
      searchable
      items={items()}
      currentValue={store.session()?.id ?? ""}
      hint="Tab all/current"
      onSelect={(value) => {
        props.onClose()
        if (value === "__new__") void store.createSession()
        else void store.openSession(value)
      }}
      onClose={props.onClose}
    />
  )
}

function SessionTreeDialog(props: { onClose: () => void }) {
  const store = useStore()
  const [showAll, setShowAll] = createSignal(false)
  const forkMeta = (session: Session) => {
    const metadata = (session.metadata ?? {}) as Record<string, unknown>
    return {
      parent: typeof metadata.forked_from === "string" ? metadata.forked_from : undefined,
      forkPoint: typeof metadata.fork_point_seq === "number" ? metadata.fork_point_seq : undefined,
    }
  }
  const forest = createMemo(() => {
    const active = store.session()
    let source = showAll() ? store.sessions() : store.projectSessions()
    if (active && !source.some((session) => session.id === active.id)) {
      source = [active, ...source]
    }
    const byId = new Map(source.map((session) => [session.id, session]))
    const children = new Map<string, Session[]>()
    const roots: Session[] = []
    for (const session of source) {
      const parent = forkMeta(session).parent
      if (parent && parent !== session.id && byId.has(parent)) {
        children.set(parent, [...(children.get(parent) ?? []), session])
      } else {
        roots.push(session)
      }
    }
    const byCreated = (items: Session[]) =>
      [...items].sort((left, right) => left.created_at.localeCompare(right.created_at))
    return { roots: byCreated(roots), children }
  })
  const items = () => {
    const active = store.session()?.id
    const rows: ListItem[] = [
      { label: "+ new session", detail: "start in the current project", value: "__new__" },
    ]
    const visit = (session: Session, depth: number, last: boolean) => {
      const meta = forkMeta(session)
      const glyph = depth === 0 ? "" : last ? "└─ " : "├─ "
      const detail = [
        meta.forkPoint !== undefined ? `fork@${meta.forkPoint}` : "",
        store.sessionRunning(session) ? "Running" : "",
        relativeTime(session.updated_at),
        session.model,
      ]
        .filter(Boolean)
        .join(" · ")
      rows.push({
        label: `${"  ".repeat(depth)}${glyph}${session.id === active ? "●" : "○"} ${session.title ?? session.id}`,
        detail,
        value: session.id,
      })
      const kids = [...(forest().children.get(session.id) ?? [])].sort((left, right) =>
        left.created_at.localeCompare(right.created_at),
      )
      for (let index = 0; index < kids.length; index += 1) {
        const child = kids[index]
        if (child) visit(child, depth + 1, index === kids.length - 1)
      }
    }
    for (const root of forest().roots) visit(root, 0, true)
    return rows
  }
  useKeyboard((key) => {
    if (key.name === "tab") {
      key.stopPropagation()
      setShowAll((value) => !value)
    }
  })
  return (
    <ListDialog
      title="conversation tree"
      searchable
      items={items()}
      hint="Tab all/current"
      onSelect={(value) => {
        props.onClose()
        if (value === "__new__") void store.createSession()
        else void store.openSession(value)
      }}
      onClose={props.onClose}
    />
  )
}

function BranchSummaryDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const data = () => store.branchSummary()
  return (
    <>
      <Modal title="branch summary" width={90} height={26} onDismiss={props.onClose}>
        <box flexDirection="column">
          <Show
            when={!store.branchSummaryLoading()}
            fallback={<text fg={theme.dim}>Summarizing branch…</text>}
          >
            <Show
              when={data()}
              fallback={
                <text fg={theme.error}>
                  {store.branchSummaryError() ?? "Open a session to summarize its branch."}
                </text>
              }
            >
              {(current) => (
                <box flexDirection="column">
                  <text fg={theme.muted}>
                    {`${current().messages ?? 0} messages · ${formatTokens(current().tokens ?? 0)} tok` +
                      (current().forked_from ? ` · forked from ${current().forked_from}` : "")}
                  </text>
                  <text fg={theme.text} wrapMode="word">
                    {current().summary ?? ""}
                  </text>
                </box>
              )}
            </Show>
          </Show>
        </box>
      </Modal>
      <EscapeHint onClose={props.onClose} />
    </>
  )
}

function CostDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const usage = () => store.usage()
  const dimensions = useDimensions()
  const pulse = createMemo(() =>
    contextPulse(store.contextReading(), dimensions().width >= 60 ? 16 : 8),
  )
  const pulseColor = () =>
    pulse().level === "critical"
      ? theme.error
      : pulse().level === "high"
        ? theme.warning
        : pulse().level === "unknown"
          ? theme.dim
          : theme.accent
  const amount = (value?: number, reportedCount?: number | null) => {
    const reported = reportedCount ?? 0
    if (reported <= 0 && !value) return "—"
    const partial = reported > 0 && reported < (usage()?.steps ?? 0)
    return `$${(value ?? 0).toFixed(6)}${partial ? " (partial)" : ""}`
  }
  const tokenValue = (value?: number | null) =>
    value === null || value === undefined ? "—" : formatTokens(value)
  const cacheHit = () => {
    const data = usage()
    if (!data) return "—"
    const ratio = data.cache_hit_percent ?? undefined
    const percent =
      ratio !== undefined
        ? ratio
        : (data.input_tokens ?? 0) > 0
          ? ((data.cache_read_tokens ?? 0) / (data.input_tokens ?? 1)) * 100
          : null
    return percent === null
      ? tokenValue(data.cache_read_tokens)
      : `${tokenValue(data.cache_read_tokens)} (${percent.toFixed(1)}%)`
  }
  const uncached = () => {
    const data = usage()
    if (!data) return "—"
    return tokenValue(
      data.uncached_input_tokens ??
        Math.max(0, (data.input_tokens ?? 0) - (data.cache_read_tokens ?? 0)),
    )
  }
  const averageInput = () => {
    const data = usage()
    if (!data) return "—"
    if (data.avg_input_tokens !== null && data.avg_input_tokens !== undefined) {
      return tokenValue(data.avg_input_tokens)
    }
    return (data.steps ?? 0) > 0 ? tokenValue((data.input_tokens ?? 0) / (data.steps ?? 1)) : "—"
  }
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    }
  })
  return (
    <Modal title="cost" width={66} height={26}>
      <box flexDirection="column" width="100%">
        <Notice>
          <MetricRow
            label="Provider-reported cost"
            value={amount(usage()?.cost, usage()?.cost_steps)}
            emphasis
          />
          <MetricRow
            label="Session allowance"
            value={amount(usage()?.allowance, usage()?.allowance_steps)}
          />
        </Notice>
        <SectionLabel>Context window</SectionLabel>
        <text fg={pulseColor()} wrapMode="word">
          {"█".repeat(pulse().filled) +
            "░".repeat(pulse().count - pulse().filled) +
            " " +
            pulse().label}
        </text>
        <text fg={theme.muted} wrapMode="word">
          {store.contextSummary()}
        </text>
        <SectionLabel>Token usage</SectionLabel>
        <MetricRow label="input" value={tokenValue(usage()?.input_tokens)} />
        <MetricRow label="cache hit" value={cacheHit()} />
        <MetricRow label="uncached input" value={uncached()} />
        <MetricRow label="output" value={tokenValue(usage()?.output_tokens)} />
        <MetricRow label="reasoning" value={tokenValue(usage()?.reasoning_tokens)} />
        <MetricRow label="write" value={tokenValue(usage()?.cache_write_tokens)} />
        <MetricRow label="steps" value={usage()?.steps ?? "—"} />
        <MetricRow label="avg input/step" value={averageInput()} />
        <Show when={store.usingChatGPTPlan()}>
          <text fg={theme.accent} wrapMode="word">
            Manage usage · https://chatgpt.com/settings/usage
          </text>
        </Show>
        <text fg={theme.dim}>Esc closes</text>
      </box>
    </Modal>
  )
}

function DoctorDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const warnings = () => store.meta()?.config_warnings ?? []
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    }
  })
  return (
    <Modal title="doctor" width={76} height={Math.min(30, 18 + warnings().length * 2)}>
      <box flexDirection="column">
        <text
          fg={theme.text}
        >{`siwah ${store.meta()?.version ?? "?"} · protocol ${store.meta()?.protocol ?? "?"}`}</text>
        <SectionLabel>Runtime</SectionLabel>
        <MetricRow label="connection" value={store.connection()} />
        <MetricRow label="model" value={store.currentModel()} />
        <MetricRow label="mode" value={store.currentMode()} />
        <SectionLabel>Provider credentials</SectionLabel>
        <For each={store.auth()?.providers ?? []}>
          {(provider) => (
            <text fg={theme.muted}>
              {`${provider.provider}: env=${provider.env_set ? "set" : "unset"} file=${provider.file_set ? "set" : "unset"}`}
            </text>
          )}
        </For>
        <Show when={warnings().length > 0}>
          <SectionLabel>Config warnings</SectionLabel>
          <For each={warnings()}>
            {(warning) => (
              <text fg={theme.warning} wrapMode="word">
                {warning}
              </text>
            )}
          </For>
        </Show>
        <text fg={theme.dim}>Esc closes</text>
      </box>
    </Modal>
  )
}

function SimpleDialog(props: { title: string; lines: string[]; onClose: () => void }) {
  const theme = useTheme()
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    }
  })
  return (
    <Modal title={props.title} width={68} height={12}>
      <box flexDirection="column">
        <For each={props.lines}>{(line) => <text fg={theme.text}>{line}</text>}</For>
        <text fg={theme.dim}>Esc closes</text>
      </box>
    </Modal>
  )
}

export function turnAnchors(messages: UiMessage[]) {
  return messages
    .filter((message) => message.role === "user" && !message.unapplied)
    .map((message, turn) => ({
      label: `Turn ${turn + 1}: ${ellipsis(message.content.split("\n")[0] ?? "", 58)}`,
      detail: relativeTime(message.createdAt),
      value: message.id,
    }))
}

function TurnsDialog(props: { onClose: () => void }) {
  const store = useStore()
  const [selected, setSelected] = createSignal<string | null>(null)
  const turn = () => turnAnchors(store.messages()).find((item) => item.value === selected())
  const checkpoint = () => checkpointForTurn(store.checkpoints(), selected())
  return (
    <Show
      when={turn()}
      fallback={
        <ListDialog
          title="turns"
          searchable
          items={turnAnchors(store.messages())}
          onSelect={setSelected}
          onClose={props.onClose}
        />
      }
    >
      {(item) => (
        <ListDialog
          title={item().label}
          items={[
            { label: "Jump to this chat", value: "jump" },
            ...(checkpoint()
              ? [{ label: "Restore files to before this chat", value: "restore" }]
              : [
                  {
                    label: "No linked checkpoint",
                    detail: "Older or unavailable checkpoint",
                    value: "unavailable",
                  },
                ]),
          ]}
          onSelect={(action) => {
            if (action === "jump") {
              store.focusMessage(item().value)
              props.onClose()
            } else if (action === "restore") {
              const target = checkpoint()
              if (target) store.openDialog({ type: "rewind", checkpoint: target })
            } else store.notify("No verified checkpoint for this chat", "warning")
          }}
          onClose={() => setSelected(null)}
        />
      )}
    </Show>
  )
}

function TranscriptSearchDialog(props: { query: string; onClose: () => void }) {
  const store = useStore()
  const search = (query: string): ListItem[] => {
    const needle = query.trim().toLowerCase()
    if (!needle) return []
    return store.messages().flatMap((message) => {
      const sources = [
        { label: message.role, content: message.content },
        ...message.diffs.map((diff) => ({ label: "diff", content: `${diff.path}\n${diff.patch}` })),
        ...message.toolCalls.flatMap((tool) => [
          { label: tool.name, content: `${tool.name} ${tool.summary}` },
          { label: tool.name, content: tool.error ?? "" },
          { label: tool.name, content: tool.output },
        ]),
      ]
      for (const source of sources) {
        const index = source.content.toLowerCase().indexOf(needle)
        if (index < 0) continue
        const excerpt = source.content
          .slice(Math.max(0, index - 12), index + needle.length + 76)
          .replace(/\s+/g, " ")
          .trim()
        return [{ label: `${source.label} · ${excerpt}`, detail: excerpt, value: message.id }]
      }
      return []
    })
  }
  return (
    <ListDialog
      title="find in session"
      searchable
      initialQuery={props.query}
      searchItems={search}
      items={[]}
      onSelect={(id) => {
        store.focusMessage(id)
        props.onClose()
      }}
      onClose={props.onClose}
    />
  )
}

function HistoryDialog(props: { onClose: () => void; onPick: (text: string) => void }) {
  const store = useStore()
  const items = () =>
    store.history().map((text, index) => ({
      label: text.split("\n")[0] ?? "",
      detail: `prompt ${index + 1}`,
      value: text,
    }))
  return (
    <ListDialog
      title="prompt history"
      searchable
      items={items()}
      onSelect={(text) => {
        props.onClose()
        props.onPick(text)
      }}
      onClose={props.onClose}
    />
  )
}

function ConnectDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const providers = () => store.auth()?.providers ?? []
  const [stage, setStage] = createSignal<"provider" | "key" | "browser" | "account" | "confirmed">(
    "provider",
  )
  const [browserFlow, setBrowserFlow] = createSignal<{ flow_id: string; url: string } | null>(null)
  const [accounts, setAccounts] = createSignal<ChatGPTAccount[]>([])
  const [accountIndex, setAccountIndex] = createSignal(0)
  const account = () => accounts()[accountIndex() - 1]
  const compact = () => dimensions().height < 24
  const providerRows = () => (compact() ? Math.max(2, Math.min(8, dimensions().height - 8)) : 8)
  const accountRows = () => (compact() ? Math.max(2, Math.min(7, dimensions().height - 8)) : 7)
  const accountStart = () => windowStart(accountIndex(), accounts().length + 1, accountRows())
  const [selected, setSelected] = createSignal(0)
  const [secret, setSecret] = createSignal("")
  const [error, setError] = createSignal<string | null>(null)
  const [busy, setBusy] = createSignal(false)
  const current = () => providers()[selected()]
  const chatGPT = () => current()?.browser_method === "chatgpt"
  const last = () => Math.max(0, providers().length - 1)
  const start = () => windowStart(selected(), providers().length, providerRows())
  const visible = () => providers().slice(start(), start() + providerRows())
  const providerState = (p: {
    scheme?: string
    env_set: boolean
    file_set: boolean
    env?: string | null
    browser_login?: boolean | null
    browser_method?: string | null
  }) => {
    if (p.scheme === "none") return "no key required"
    if (p.env_set) return `env ${p.env ?? "set"}`
    if (p.browser_method === "chatgpt") {
      return p.file_set ? "ChatGPT plan connected" : "Continue with ChatGPT"
    }
    if (p.file_set) return "auth file saved"
    if (p.browser_login) return "browser sign-in"
    if (p.env) return `needs ${p.env}`
    return "API key required"
  }
  const bullets = () => maskedSecret(secret())
  const createDefaults = async () => {
    if (busy()) return
    setBusy(true)
    setError(null)
    try {
      await store.ensureProviders()
      if ((store.auth()?.providers ?? []).length === 0) {
        setError("No providers were created. Restart siwah once and reopen /connect.")
      } else {
        store.notify("Provider presets available", "success")
      }
    } catch (err) {
      setError(
        `${err instanceof Error ? err.message : String(err)}. Restart siwah once if this daemon is older.`,
      )
    } finally {
      setBusy(false)
    }
  }
  const startBrowser = async (provider: string, clientId?: string) => {
    setBusy(true)
    setError(null)
    try {
      const flow = await store.startBrowserLogin(provider, clientId)
      if (!flow.flow_id || !flow.url) throw new Error("Browser sign-in is unavailable.")
      setBrowserFlow({ flow_id: flow.flow_id, url: flow.url })
      setStage("browser")
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }
  const chooseProvider = async (apiKey = false) => {
    const provider = current()
    if (!provider) return
    if (provider.env_set) {
      store.notify(
        `${provider.provider} already uses ${provider.env ?? "its environment key"}`,
        "info",
      )
      props.onClose()
      return
    }
    if (provider.scheme === "none") {
      store.notify(`${provider.provider} does not require a key`, "info")
      props.onClose()
      return
    }
    setError(null)
    if (provider.browser_method === "chatgpt") {
      setBusy(true)
      try {
        setAccounts(await store.chatGPTAccounts())
        setAccountIndex(0)
        setStage("account")
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err))
      } finally {
        setBusy(false)
      }
      return
    }
    if (!provider.browser_login || apiKey) {
      setStage("key")
      return
    }
    await startBrowser(provider.provider)
  }
  const signOutChatGPT = async () => {
    const selectedAccount = account()
    if (!selectedAccount?.connected) return
    setBusy(true)
    setError(null)
    try {
      const revoked = await store.chatGPTSignOut(selectedAccount.client_id)
      setAccounts(await store.chatGPTAccounts())
      store.notify(
        revoked
          ? "Signed out of ChatGPT"
          : "Signed out locally. Check connected apps in ChatGPT Settings.",
        revoked ? "success" : "warning",
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }
  const submit = async () => {
    const provider = current()
    if (!provider) {
      setError("Select a configured provider first.")
      return
    }
    if (!chatGPT() && !secret().trim()) {
      setError(stage() === "browser" ? "The sign-in code is empty." : "The API key is empty.")
      return
    }
    if (busy()) return
    setBusy(true)
    setError(null)
    try {
      const flow = browserFlow()
      if (stage() === "browser" && flow) {
        await store.finishBrowserLogin(
          provider.provider,
          flow.flow_id,
          chatGPT() ? undefined : secret().trim(),
        )
      } else {
        await store.login(provider.provider, secret().trim())
      }
      if (chatGPT() && accounts().length === 0) {
        setStage("confirmed")
      } else {
        store.notify(`Connected ${provider.provider}`, "success")
        props.onClose()
      }
    } catch (err) {
      if (stage() === "browser" && !(err instanceof ApiError && err.code === "auth_pending")) {
        setStage(chatGPT() ? "account" : "provider")
        setBrowserFlow(null)
        setSecret("")
      }
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }
  usePaste((event) => {
    if (stage() === "provider" || stage() === "account" || chatGPT() || busy()) return
    event.preventDefault()
    event.stopPropagation()
    if (event.metadata?.kind === "binary") return
    setSecret((value) => value + new TextDecoder().decode(event.bytes).replace(/[\r\n]/g, ""))
  })
  const dismiss = () => {
    if (busy()) return
    if (stage() === "provider" || stage() === "confirmed") props.onClose()
    else {
      setStage(stage() === "browser" && chatGPT() ? "account" : "provider")
      setBrowserFlow(null)
      setSecret("")
      setError(null)
    }
  }
  useKeyboard((key) => {
    if (busy()) return
    if (stage() === "confirmed") {
      if (key.name === "return" || key.name === "escape") {
        key.stopPropagation()
        props.onClose()
      }
      return
    }
    if (key.name === "escape") {
      key.stopPropagation()
      dismiss()
      return
    }
    if (stage() === "account") {
      if (key.name === "up" || key.name === "down") {
        const direction = key.name === "up" ? -1 : 1
        key.stopPropagation()
        setAccountIndex((value) => Math.max(0, Math.min(accounts().length, value + direction)))
      } else if (key.name === "return") {
        key.stopPropagation()
        const provider = current()
        if (provider) void startBrowser(provider.provider, account()?.client_id)
      } else if (key.name === "d") {
        key.stopPropagation()
        void signOutChatGPT()
      }
      return
    }
    if (stage() === "provider") {
      if (key.name === "up" || key.name === "k") {
        key.stopPropagation()
        setSelected((value) => Math.max(0, value - 1))
      } else if (key.name === "down" || key.name === "j") {
        key.stopPropagation()
        setSelected((value) => Math.min(last(), value + 1))
      } else if (key.name === "pageup" || key.name === "pagedown") {
        if (compact()) return
        key.stopPropagation()
        setSelected((value) =>
          key.name === "pageup"
            ? Math.max(0, value - providerRows())
            : Math.min(last(), value + providerRows()),
        )
      } else if (key.name === "home") {
        key.stopPropagation()
        setSelected(0)
      } else if (key.name === "end") {
        key.stopPropagation()
        setSelected(last())
      } else if (key.name === "a") {
        key.stopPropagation()
        void createDefaults()
      } else if (key.name === "return" || key.name === "p") {
        key.stopPropagation()
        if (providers().length === 0) void createDefaults()
        else void chooseProvider(key.name === "p")
      }
      return
    }
    if (key.name === "return") {
      key.stopPropagation()
      void submit()
      return
    }
    if (chatGPT()) return
    if (key.name === "backspace" || key.name === "delete") {
      key.stopPropagation()
      setSecret((value) => value.slice(0, -1))
      return
    }
    if (key.ctrl || key.meta) return
    const text = key.sequence?.replace(/[\r\n]/g, "") ?? ""
    if (text.length > 0 && !text.startsWith("\x1b")) {
      key.stopPropagation()
      setSecret((value) => value + text)
    }
  })
  const home = process.env.SIWAH_HOME ?? join(homedir(), ".siwah")
  const configFile = process.env.SIWAH_CONFIG ?? join(home, "harness", "config.toml")
  return (
    <Modal title="connect provider" width={80} height={22} escapeCloses={false} onDismiss={dismiss}>
      <box flexDirection="column" flexGrow={1}>
        <text fg={theme.muted} wrapMode="word">
          {stage() === "provider"
            ? "01 Provider · 02 Authentication"
            : stage() === "confirmed"
              ? "✓ Authentication complete"
              : "01 Provider · 02 Authentication in progress"}
        </text>
        <Show
          when={providers().length > 0}
          fallback={
            <box flexDirection="column">
              <text fg={theme.warning}>No providers are configured.</text>
              <text fg={theme.text} wrapMode="word">
                Press Enter to add the built-in provider presets to config.toml.
              </text>
              <text fg={theme.dim}>{`Config: ${configFile}`}</text>
            </box>
          }
        >
          <Show
            when={stage() === "provider"}
            fallback={
              <Show
                when={stage() !== "confirmed"}
                fallback={
                  <box flexDirection="column">
                    <SectionLabel>You're using your ChatGPT plan</SectionLabel>
                    <text fg={theme.text} wrapMode="word">
                      Eligible requests use your ChatGPT plan. Manage usage in /cost or at
                      https://chatgpt.com/settings/usage.
                    </text>
                    <text fg={theme.accent} onMouseDown={props.onClose}>
                      Got it
                    </text>
                  </box>
                }
              >
                <Show
                  when={stage() !== "account"}
                  fallback={
                    <box flexDirection="column">
                      <SectionLabel>ChatGPT accounts</SectionLabel>
                      <For
                        each={[null, ...accounts()].slice(
                          accountStart(),
                          accountStart() + accountRows(),
                        )}
                      >
                        {(item, index) => {
                          const row = () => accountStart() + index()
                          return (
                            <box
                              id={`chatgpt-account-${row()}`}
                              flexDirection="row"
                              width="100%"
                              backgroundColor={
                                row() === accountIndex() ? theme.selection : undefined
                              }
                              onMouseDown={(event) => {
                                event.stopPropagation()
                                if (event.button === 0) setAccountIndex(row())
                              }}
                            >
                              <text fg={row() === accountIndex() ? theme.accent : theme.text}>
                                {`${row() === accountIndex() ? "› " : "  "}${item?.label ?? "Add a ChatGPT account"}${item?.active ? " · active" : item?.connected ? "" : item ? " · signed out" : ""}`}
                              </text>
                            </box>
                          )
                        }}
                      </For>
                      <text fg={theme.dim} wrapMode="word">
                        ↑/↓ or click select · Enter signs in · D signs out · Esc goes back
                      </text>
                    </box>
                  }
                >
                  <box flexDirection="column">
                    <SectionLabel>{`Provider: ${current()?.provider ?? ""}`}</SectionLabel>
                    <text fg={theme.dim}>{`API: ${current()?.api ?? "openai_chat"}`}</text>
                    <Show
                      when={stage() === "browser"}
                      fallback={
                        <text fg={theme.dim}>
                          {current()?.env
                            ? `Credential env: ${current()?.env}`
                            : "Enter your provider API key."}
                        </text>
                      }
                    >
                      <text fg={theme.dim} wrapMode="word">
                        {chatGPT()
                          ? "Finish signing in with ChatGPT in your browser, then press Enter."
                          : "Sign in with OpenRouter in your browser, then paste the one-time code here."}
                      </text>
                      <text fg={theme.accent} wrapMode="char">
                        {browserFlow()?.url}
                      </text>
                    </Show>
                    <Show when={!chatGPT()}>
                      <box backgroundColor={theme.panelAlt} paddingX={1} marginY={1}>
                        <text
                          fg={theme.text}
                        >{`${stage() === "browser" ? "Code" : "Key"}: ${bullets()}`}</text>
                      </box>
                      <text fg={theme.dim}>Input is hidden. Press Enter to submit.</text>
                    </Show>
                  </box>
                </Show>
              </Show>
            }
          >
            <text fg={theme.dim}>
              Select a provider from the daemon config. Names and keys come from config.toml.
            </text>
            <For each={visible()}>
              {(provider, index) => {
                const row = () => start() + index()
                return (
                  <box
                    flexDirection="row"
                    justifyContent="space-between"
                    backgroundColor={row() === selected() ? theme.selection : undefined}
                    paddingX={1}
                    onMouseDown={() => {
                      setSelected(row())
                      void chooseProvider()
                    }}
                  >
                    <text fg={row() === selected() ? theme.accent : theme.text}>
                      {`${row() === selected() ? "› " : "  "}${provider.provider}`}
                    </text>
                    <text fg={theme.dim}>{providerState(provider)}</text>
                  </box>
                )
              }}
            </For>
            <text fg={theme.dim}>↑/↓ move · Enter connect · P use API key</text>
          </Show>
        </Show>
        <Show when={error()}>
          <text fg={theme.error} wrapMode="word">
            {error()}
          </text>
        </Show>
        <box flexGrow={1} />
        <text fg={theme.dim}>
          {busy()
            ? providers().length === 0
              ? "Creating default providers…"
              : "Connecting…"
            : stage() === "confirmed"
              ? "Enter continues"
              : stage() === "account"
                ? "↑/↓ select an account"
                : stage() !== "provider"
                  ? "Enter submits · Esc goes back"
                  : providers().length === 0
                    ? "Enter creates defaults · Esc closes"
                    : "A add provider presets · Esc closes"}
        </text>
      </box>
    </Modal>
  )
}

function McpDialog(props: { onClose: () => void }) {
  const store = useStore()
  const items = createMemo(() =>
    store.mcpServers().map((server) => ({
      label: server.name,
      detail: [
        server.status === "unprobed" ? "not checked yet" : server.status,
        server.tools?.length ? `${server.tools.length} tools` : "",
        server.latency_ms !== null && server.latency_ms !== undefined
          ? `${server.latency_ms} ms`
          : "",
        server.error ?? "",
      ]
        .filter(Boolean)
        .join(" · "),
      value: server.name,
    })),
  )
  return (
    <ListDialog
      title="mcp servers"
      items={items()}
      retainSelection
      emptyLabel={
        store.mcpError() ??
        (store.mcpLoading() ? "Loading MCP servers…" : "No MCP servers configured.")
      }
      hint={
        items().length
          ? (store.mcpError() ??
            (store.mcpLoading() ? "Checking connections…" : "Enter reconnects the selected server"))
          : store.mcpLoading()
            ? undefined
            : "Add a server with siwah mcp add"
      }
      onSelect={(name) => void store.restartMcp(name)}
      onClose={props.onClose}
    />
  )
}

function ContextDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const data = () => store.contextBreakdown()
  const share = (tokens: number, total: number) =>
    total > 0 ? `${Math.round((tokens / total) * 100)}%` : "0%"
  const cacheHit = (current: ContextBreakdown) => {
    const percent =
      current.cache_hit_percent ??
      ((current.provider_input_tokens ?? 0) > 0
        ? ((current.cache_read_tokens ?? 0) / (current.provider_input_tokens ?? 1)) * 100
        : null)
    return percent === null
      ? formatTokens(current.cache_read_tokens ?? 0)
      : `${formatTokens(current.cache_read_tokens ?? 0)} (${percent.toFixed(1)}%)`
  }
  const modalHeight = () => Math.min(30, Math.max(25, 12 + (data()?.sections?.length ?? 0) * 2))
  return (
    <>
      <Modal title="context breakdown" width={88} height={modalHeight()} onDismiss={props.onClose}>
        <box flexDirection="column">
          <Show
            when={!store.contextLoading()}
            fallback={<text fg={theme.dim}>Calculating context…</text>}
          >
            <Show
              when={data()}
              fallback={
                <text fg={theme.error}>
                  {store.contextError() ?? "Open a session to inspect context."}
                </text>
              }
            >
              {(current) => (
                <box flexDirection="column">
                  <For each={current().sections ?? []}>
                    {(section) => (
                      <box flexDirection="column">
                        <box flexDirection="row" justifyContent="space-between">
                          <text fg={theme.text}>{section.name ?? ""}</text>
                          <text fg={theme.accent}>
                            {`${formatTokens(section.tokens ?? 0)} tok · ${share(
                              section.tokens ?? 0,
                              current().total ?? 0,
                            )}`}
                          </text>
                        </box>
                        <Show when={section.detail}>
                          <text fg={theme.dim} wrapMode="word">
                            {section.detail}
                          </text>
                        </Show>
                      </box>
                    )}
                  </For>
                  <text fg={theme.muted}>
                    {`Total ${formatTokens(current().total ?? 0)} tok${
                      current().context_window
                        ? ` · ${current().context_percent ?? 0}% of ${formatTokens(current().context_window ?? 0)}`
                        : ""
                    }`}
                  </text>
                  <Show when={current().provider_input_tokens !== null}>
                    <text fg={theme.muted}>
                      {`Provider input ${formatTokens(current().provider_input_tokens ?? 0)} tok · cache hit ${cacheHit(
                        current(),
                      )} · uncached ${formatTokens(current().uncached_input_tokens ?? 0)} · write ${formatTokens(
                        current().cache_write_tokens ?? 0,
                      )}`}
                    </text>
                  </Show>
                  <text fg={theme.muted}>
                    {`Cost $${(current().cost ?? 0).toFixed(6)} · allowance $${(
                      current().allowance ?? 0
                    ).toFixed(6)}`}
                  </text>
                </box>
              )}
            </Show>
          </Show>
        </box>
      </Modal>
      <EscapeHint onClose={props.onClose} />
    </>
  )
}

function AgentsDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const board = () => store.teamBoard()
  return (
    <>
      <Modal title="agents · team board" width={88} height={26} onDismiss={props.onClose}>
        <box flexDirection="column">
          <Show
            when={!store.teamLoading()}
            fallback={<text fg={theme.dim}>Loading team board…</text>}
          >
            <Show
              when={board()}
              fallback={
                <text fg={theme.error}>
                  {store.teamError() ?? "No team board is available for this session."}
                </text>
              }
            >
              {(current) => (
                <box flexDirection="column">
                  <text fg={theme.muted}>{`Team ${current().team_id}`}</text>
                  <SectionLabel>Tasks</SectionLabel>
                  <Show
                    when={(current().tasks ?? []).length > 0}
                    fallback={<text fg={theme.dim}>No shared tasks yet.</text>}
                  >
                    <For each={current().tasks ?? []}>
                      {(task) => (
                        <text fg={theme.text} wrapMode="word">
                          {`[${task.id}] ${task.status}${task.owner ? ` · ${task.owner}` : ""} · ${task.title}`}
                        </text>
                      )}
                    </For>
                  </Show>
                  <SectionLabel>Members</SectionLabel>
                  <Show
                    when={(current().members ?? []).length > 0}
                    fallback={<text fg={theme.dim}>No teammates spawned yet.</text>}
                  >
                    <For each={current().members ?? []}>
                      {(member) => (
                        <text fg={theme.text} wrapMode="word">
                          {`${member.name} (${member.role}) · ${member.status}${member.task_id ? ` · ${member.task_id}` : ""}`}
                        </text>
                      )}
                    </For>
                  </Show>
                  <SectionLabel>Messages</SectionLabel>
                  <Show
                    when={(current().messages ?? []).length > 0}
                    fallback={<text fg={theme.dim}>No team messages yet.</text>}
                  >
                    <For each={(current().messages ?? []).slice(-12)}>
                      {(message) => (
                        <text fg={theme.muted} wrapMode="word">
                          {`${message.sender_name} → ${message.recipient}: ${message.text}`}
                        </text>
                      )}
                    </For>
                  </Show>
                </box>
              )}
            </Show>
          </Show>
        </box>
      </Modal>
      <EscapeHint onClose={props.onClose} />
    </>
  )
}

const TASK_STATUS_GLYPHS: Record<string, string> = {
  pending: "○",
  running: "●",
  completed: "✓",
  failed: "✗",
  cancelled: "⊘",
}

function taskIsTerminal(status: string): boolean {
  return status === "completed" || status === "failed" || status === "cancelled"
}

function TasksDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const [selected, setSelected] = createSignal(0)
  const [view, setView] = createSignal<"tasks" | "output">("tasks")
  const [output, setOutput] = createSignal<TaskOutput | null>(null)
  const [outputText, setOutputText] = createSignal("")
  const [outputScroll, setOutputScroll] = createSignal(0)
  const [outputLoading, setOutputLoading] = createSignal(false)
  const [stopping, setStopping] = createSignal<string | null>(null)
  const tasks = () => store.tasks()
  const selectedTask = (): TaskView | undefined => {
    const items = tasks()
    if (items.length === 0) return undefined
    return items[Math.max(0, Math.min(selected(), items.length - 1))]
  }
  const modalWidth = () => Math.max(48, Math.min(96, dimensions().width - 4))
  const modalHeight = () => Math.max(14, Math.min(30, dimensions().height - 6))
  const contentWidth = () => Math.max(20, modalWidth() - 6)
  const statusColor = (status: string) => {
    if (status === "running") return theme.accent
    if (status === "completed") return theme.success
    if (status === "failed") return theme.error
    if (status === "cancelled") return theme.warning
    return theme.muted
  }
  const visibleTasks = createMemo(() => {
    const items = tasks()
    const start = windowStart(selected(), items.length, 7)
    return items.slice(start, start + 7).map((task, offset) => ({ task, index: start + offset }))
  })
  const previewLines = () => {
    const value = sanitizeTerminalText(selectedTask()?.output_preview ?? "").trimEnd()
    if (!value) return []
    return value.split("\n").slice(-4)
  }
  const errorText = () => sanitizeTerminalText(selectedTask()?.error ?? "").trim()
  const outputHeader = () => {
    const task = selectedTask()
    if (!task) return "No task selected."
    const current = output()
    const parts = [sanitizeTerminalText(task.id), sanitizeTerminalText(task.status)]
    if (current?.kind) parts.push(sanitizeTerminalText(current.kind))
    if (current) parts.push(`${current.bytes} bytes`)
    if (current?.truncated) parts.push("truncated")
    return parts.join(" · ")
  }
  const referenceSummary = () => {
    const reference = selectedTask()?.output_reference ?? {}
    if (Object.keys(reference).length === 0) return ""
    const parts: string[] = []
    if (typeof reference.kind === "string") parts.push(reference.kind)
    if (typeof reference.bytes === "number") parts.push(`${reference.bytes} bytes`)
    if (reference.truncated === true) parts.push("truncated")
    return parts.join(" · ")
  }
  const outputLines = createMemo(() => outputText().split("\n"))
  const outputViewport = () => Math.max(4, modalHeight() - 9)
  const maxOutputScroll = () => Math.max(0, outputLines().length - outputViewport())
  const visibleOutput = createMemo(() => {
    const lines = outputLines()
    const start = Math.max(0, Math.min(outputScroll(), maxOutputScroll()))
    return lines.slice(start, start + outputViewport())
  })
  const scrollOutput = (delta: number) => {
    setOutputScroll((value) => Math.max(0, Math.min(maxOutputScroll(), value + delta)))
  }
  const loadOutput = async (task: TaskView, append: boolean) => {
    if (outputLoading()) return
    setOutputLoading(true)
    try {
      const offset = append ? outputText().length : 0
      const result = await store.taskOutput(task.id, offset, 200_000)
      if (!result) return
      if (!append) {
        setOutput(result)
        setOutputText(result.text.slice(0, 1_000_000))
        setOutputScroll(0)
      } else {
        setOutput(result)
        setOutputText((current) => (current + result.text).slice(0, 1_000_000))
      }
    } finally {
      setOutputLoading(false)
    }
  }
  const openOutput = (task: TaskView) => {
    setView("output")
    setOutput(null)
    setOutputText("")
    setOutputScroll(0)
    void loadOutput(task, false)
  }
  const loadMoreOutput = () => {
    const task = selectedTask()
    const current = output()
    if (!task || !current || current.complete) return
    void loadOutput(task, true)
  }
  const openTranscript = (task: TaskView) => {
    if (!task.child_session_id) {
      store.notify(`Task ${task.id} has no child transcript`, "info")
      return
    }
    store.openDialog({
      type: "actor-transcript",
      sessionId: task.child_session_id,
      title: task.title,
      status: task.status,
    })
  }
  const stopSelected = async () => {
    const task = selectedTask()
    if (!task || stopping()) return
    if (taskIsTerminal(task.status)) {
      store.notify(`Task ${task.id} is already ${task.status}`, "info")
      return
    }
    if (!task.cancel_supported) {
      store.notify(`Task ${task.id} cannot be cancelled`, "warning")
      return
    }
    setStopping(task.id)
    try {
      await store.cancelTask(task.id)
    } finally {
      setStopping(null)
    }
  }
  createEffect(() => {
    const count = tasks().length
    if (count === 0) setSelected(0)
    else setSelected((value) => Math.min(value, count - 1))
  })
  useKeyboard((key) => {
    if (key.ctrl || key.meta) return
    if (view() === "output") {
      if (key.name === "escape") {
        key.stopPropagation()
        setView("tasks")
      } else if (key.name === "up" || key.name === "k") {
        key.stopPropagation()
        scrollOutput(-1)
      } else if (key.name === "down" || key.name === "j") {
        key.stopPropagation()
        scrollOutput(1)
      } else if (key.name === "pageup") {
        key.stopPropagation()
        scrollOutput(-Math.max(1, outputViewport() - 1))
      } else if (key.name === "pagedown") {
        key.stopPropagation()
        scrollOutput(Math.max(1, outputViewport() - 1))
      } else if (key.name === "home") {
        key.stopPropagation()
        setOutputScroll(0)
      } else if (key.name === "end") {
        key.stopPropagation()
        setOutputScroll(maxOutputScroll())
      } else if (key.name === "r") {
        key.stopPropagation()
        const task = selectedTask()
        if (task) void loadOutput(task, false)
      } else if (key.name === "return" || key.name === "m") {
        key.stopPropagation()
        loadMoreOutput()
      }
      return
    }
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    } else if (key.name === "up" || key.name === "k") {
      key.stopPropagation()
      setSelected((value) => Math.max(0, value - 1))
    } else if (key.name === "down" || key.name === "j") {
      key.stopPropagation()
      setSelected((value) => Math.min(Math.max(0, tasks().length - 1), value + 1))
    } else if (key.name === "pageup") {
      key.stopPropagation()
      setSelected((value) => Math.max(0, value - 7))
    } else if (key.name === "pagedown") {
      key.stopPropagation()
      setSelected((value) => Math.min(Math.max(0, tasks().length - 1), value + 7))
    } else if (key.name === "home") {
      key.stopPropagation()
      setSelected(0)
    } else if (key.name === "end") {
      key.stopPropagation()
      setSelected(Math.max(0, tasks().length - 1))
    } else if (key.name === "r") {
      key.stopPropagation()
      void store.reloadTasks()
    } else if (key.name === "return" || key.name === "o") {
      key.stopPropagation()
      const task = selectedTask()
      if (task) openOutput(task)
    } else if (key.name === "t") {
      key.stopPropagation()
      const task = selectedTask()
      if (task) openTranscript(task)
    } else if (key.name === "c") {
      key.stopPropagation()
      void stopSelected()
    }
  })
  return (
    <Modal
      title={view() === "output" ? "task output" : "task inspector"}
      width={modalWidth()}
      height={modalHeight()}
      escapeCloses={false}
      onClose={props.onClose}
    >
      <Show
        when={view() === "tasks"}
        fallback={
          <box flexDirection="column" minWidth={0} gap={0}>
            <text fg={theme.muted} wrapMode="word">
              {outputHeader()}
            </text>
            <Show
              when={!outputLoading()}
              fallback={<text fg={theme.dim}>Loading task output…</text>}
            >
              <Show
                when={output()?.available || output()?.preview}
                fallback={
                  <text fg={theme.dim} wrapMode="word">
                    No output has been captured for this task yet.
                  </text>
                }
              >
                <Show when={output()?.available}>
                  <For each={visibleOutput()}>
                    {(line) => (
                      <text fg={theme.text} wrapMode="none">
                        {clipCells(line || " ", contentWidth())}
                      </text>
                    )}
                  </For>
                </Show>
                <Show when={!output()?.available && output()?.preview}>
                  <text fg={theme.text} wrapMode="word">
                    {sanitizeTerminalText(output()?.preview ?? "")}
                  </text>
                </Show>
              </Show>
            </Show>
            <text fg={theme.dim} wrapMode="word">
              {`${
                outputText()
                  ? `${Math.min(outputScroll() + 1, maxOutputScroll() + 1)}/${
                      maxOutputScroll() + 1
                    } · `
                  : ""
              }${
                output() && !output()?.complete ? "m load more · " : ""
              }↑/↓ scroll · PgUp/PgDn · r reload · Esc back`}
            </text>
          </box>
        }
      >
        <box flexDirection="column" minWidth={0} gap={0}>
          <box flexDirection="row" gap={1} minWidth={0}>
            <text fg={theme.accent}>tasks</text>
            <text fg={theme.muted}>
              {`${tasks().length} ${tasks().length === 1 ? "task" : "tasks"}${
                tasks().filter((task) => task.status === "running").length
                  ? ` · ${tasks().filter((task) => task.status === "running").length} running`
                  : ""
              }`}
            </text>
            <Show when={stopping()}>
              <text fg={theme.warning}>{`· stopping ${stopping()}…`}</text>
            </Show>
            <Show when={store.tasksLoading()}>
              <text fg={theme.dim}>· refreshing…</text>
            </Show>
          </box>
          <Show when={store.tasksError()}>
            <text fg={theme.error} wrapMode="word">
              {`Error: ${sanitizeTerminalText(store.tasksError() ?? "")}`}
            </text>
          </Show>
          <Show
            when={tasks().length > 0}
            fallback={
              <text fg={theme.dim} wrapMode="word">
                No background agents or shell tasks yet. Background work appears here with progress,
                output, and transcript links.
              </text>
            }
          >
            <For each={visibleTasks()}>
              {(entry) => (
                <box
                  flexDirection="row"
                  gap={1}
                  height={1}
                  paddingX={1}
                  backgroundColor={entry.index === selected() ? theme.selection : undefined}
                  onMouseDown={(event) => {
                    event.stopPropagation()
                    if (event.button === 0) setSelected(entry.index)
                  }}
                >
                  <text fg={statusColor(entry.task.status)} width={1} flexShrink={0}>
                    {TASK_STATUS_GLYPHS[entry.task.status] ?? "?"}
                  </text>
                  <text
                    fg={entry.index === selected() ? theme.accent : theme.muted}
                    width={10}
                    flexShrink={0}
                    wrapMode="none"
                  >
                    {clipCells(sanitizeTerminalText(entry.task.status), 10)}
                  </text>
                  <text
                    fg={entry.index === selected() ? theme.accent : theme.text}
                    wrapMode="none"
                    flexGrow={1}
                    minWidth={0}
                  >
                    {clipCells(
                      `${sanitizeTerminalText(entry.task.type)} · ${sanitizeTerminalText(
                        entry.task.title,
                      )}`,
                      Math.max(8, contentWidth() - 18),
                    )}
                  </text>
                </box>
              )}
            </For>
            <Show when={selectedTask()}>
              {(task) => (
                <box
                  flexDirection="column"
                  marginTop={1}
                  paddingX={1}
                  border={["left"]}
                  borderColor={statusColor(task().status)}
                  minWidth={0}
                >
                  <text fg={theme.text} wrapMode="word">
                    {sanitizeTerminalText(task().title) || "untitled task"}
                  </text>
                  <text fg={theme.muted} wrapMode="word">
                    {`${sanitizeTerminalText(task().id)} · ${sanitizeTerminalText(
                      task().type,
                    )} · ${sanitizeTerminalText(task().status)}${
                      task().progress_message
                        ? ` · ${sanitizeTerminalText(task().progress_message ?? "")}`
                        : ""
                    }`}
                  </text>
                  <Show when={task().description?.trim()}>
                    <text fg={theme.text} wrapMode="word">
                      {sanitizeTerminalText(task().description)}
                    </text>
                  </Show>
                  <Show when={task().originating_tool_call_id}>
                    <text fg={theme.dim} wrapMode="word">
                      {`tool call: ${sanitizeTerminalText(task().originating_tool_call_id ?? "")}`}
                    </text>
                  </Show>
                  <Show when={referenceSummary()}>
                    <text fg={theme.dim} wrapMode="word">
                      {`output: ${referenceSummary()}`}
                    </text>
                  </Show>
                  <Show when={previewLines().length > 0}>
                    <text fg={theme.dim}>output preview</text>
                    <For each={previewLines()}>
                      {(line) => (
                        <text fg={theme.text} wrapMode="word">
                          {line || " "}
                        </text>
                      )}
                    </For>
                  </Show>
                  <Show when={errorText()}>
                    <text fg={theme.error} wrapMode="word">
                      {`error: ${errorText()}`}
                    </text>
                  </Show>
                  <Show when={task().child_session_id}>
                    <text fg={theme.dim} wrapMode="word">
                      {`transcript: ${sanitizeTerminalText(task().child_session_id ?? "")} · t to open`}
                    </text>
                  </Show>
                  <text fg={theme.dim} wrapMode="word">
                    {taskIsTerminal(task().status)
                      ? "Task finished."
                      : task().cancel_supported
                        ? "c stops this task; status updates only after the daemon confirms."
                        : "This task cannot be stopped from the inspector."}
                  </text>
                </box>
              )}
            </Show>
          </Show>
          <text fg={theme.dim} wrapMode="word">
            ↑/↓ move · Enter output · t transcript · c stop · r refresh · Esc close
          </text>
        </box>
      </Show>
    </Modal>
  )
}

function ResourceError(props: { message: string; onRetry: () => void }) {
  const theme = useTheme()
  return (
    <box flexDirection="column" gap={1}>
      <text fg={theme.error} wrapMode="word">
        {props.message}
      </text>
      <text
        fg={theme.accent}
        onMouseDown={(event) => {
          event.stopPropagation()
          if (event.button === 0) props.onRetry()
        }}
      >
        r retry
      </text>
    </box>
  )
}

function SkillsDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const [skills, { refetch }] = createResource(() => store.listSkills())
  const error = () => store.skillsError()
  const retry = () => {
    void refetch()
  }
  const items = () =>
    (skills()?.skills ?? []).map((skill) => ({
      label: skill.name,
      detail: skill.description,
      value: skill.name,
    }))
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    } else if (key.name === "r" && !skills.loading && error()) {
      key.stopPropagation()
      retry()
    }
  })
  return (
    <Show
      when={!skills.loading && error() ? error() : null}
      fallback={
        <Show
          when={skills()}
          fallback={
            <Modal title="skills" width={78} height={12}>
              <text fg={theme.dim}>Loading skills…</text>
            </Modal>
          }
        >
          <Show
            when={items().length > 0}
            fallback={
              <SimpleDialog
                title="skills"
                lines={[
                  "No skills yet.",
                  "The agent can create one with skill_manage; it appears in the next session.",
                ]}
                onClose={props.onClose}
              />
            }
          >
            <ListDialog
              title="skills"
              items={items()}
              onSelect={(name) => store.openDialog({ type: "skill", name })}
              onClose={props.onClose}
            />
          </Show>
        </Show>
      }
    >
      {(message) => (
        <Modal title="skills" width={78} height={12} onDismiss={props.onClose}>
          <box flexDirection="column" flexGrow={1}>
            <ResourceError message={message()} onRetry={retry} />
            <box flexGrow={1} />
            <text fg={theme.dim}>r retry · Esc closes</text>
          </box>
        </Modal>
      )}
    </Show>
  )
}

function LearnedDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const [graph, { refetch }] = createResource(() => store.learning())
  const error = () => store.learningError()
  const retry = () => {
    void refetch()
  }
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    } else if (key.name === "r" && !graph.loading && error()) {
      key.stopPropagation()
      retry()
    }
  })
  return (
    <Modal title="learned" width={88} height={28} onDismiss={props.onClose}>
      <box flexDirection="column" flexGrow={1} gap={1}>
        <Show
          when={graph()}
          fallback={
            <Show
              when={!graph.loading && error() ? error() : null}
              fallback={<text fg={theme.dim}>Loading learning state…</text>}
            >
              {(message) => <ResourceError message={message()} onRetry={retry} />}
            </Show>
          }
        >
          {(value) => (
            <>
              <Notice>
                <text fg={theme.accent}>
                  {`${value().skills?.length ?? 0} skills · ${value().lessons?.length ?? 0} lessons`}
                </text>
              </Notice>
              <SectionLabel>skills</SectionLabel>
              <For
                each={(value().skills ?? []).slice(0, 10)}
                fallback={<text fg={theme.dim}>No skills yet.</text>}
              >
                {(skill) => (
                  <text fg={skill.state === "archived" ? theme.dim : theme.muted} wrapMode="word">
                    {`${skill.name} [${skill.state}] · used ${skill.use_count}× · ${skill.description}`}
                  </text>
                )}
              </For>
              <SectionLabel>lessons</SectionLabel>
              <For
                each={(value().lessons ?? []).slice(0, 8)}
                fallback={<text fg={theme.dim}>No lessons yet.</text>}
              >
                {(lesson) => (
                  <text fg={theme.muted} wrapMode="word">
                    {`[${lesson.confidence}] ${lesson.cue}: ${lesson.lesson}`}
                  </text>
                )}
              </For>
            </>
          )}
        </Show>
        <box flexGrow={1} />
        <text fg={theme.dim}>
          {error() && !graph.loading ? "r retry · Esc closes" : "Esc closes"}
        </text>
      </box>
    </Modal>
  )
}

function SkillContentDialog(props: { name: string; onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const [skill, { refetch }] = createResource(() => store.skill(props.name))
  const error = () => store.skillError()
  const retry = () => {
    void refetch()
  }
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    } else if (key.name === "r" && !skill.loading && error()) {
      key.stopPropagation()
      retry()
    }
  })
  return (
    <Modal title={`skill · ${props.name}`} width={90} height={26} onDismiss={props.onClose}>
      <box flexDirection="column" flexGrow={1}>
        <Show
          when={skill()}
          fallback={
            <Show
              when={!skill.loading && error() ? error() : null}
              fallback={<text fg={theme.dim}>Loading skill…</text>}
            >
              {(message) => <ResourceError message={message()} onRetry={retry} />}
            </Show>
          }
        >
          {(value) => (
            <>
              <Notice>
                <text fg={theme.accent}>{value().description}</text>
              </Notice>
              <text fg={theme.text} wrapMode="word">
                {value().content}
              </text>
            </>
          )}
        </Show>
        <box flexGrow={1} />
        <text fg={theme.dim}>
          {error() && !skill.loading ? "r retry · Esc closes" : "Esc closes"}
        </text>
      </box>
    </Modal>
  )
}

function CheckpointsDialog(props: { onClose: () => void }) {
  const store = useStore()
  const [showAll, setShowAll] = createSignal(false)
  const items = () => [
    {
      label: showAll() ? "Show turn checkpoints only" : "Show all checkpoints",
      value: "__toggle__",
    },
    ...store
      .checkpoints()
      .filter((checkpoint) => showAll() || isTurnCheckpoint(checkpoint.label))
      .map((checkpoint) => ({
        label: checkpointCaption(checkpoint, store.messages()),
        detail: localCheckpointTime(checkpoint.created_at),
        value: checkpoint.id,
      })),
  ]
  return (
    <Show
      when={store.checkpoints().length > 0}
      fallback={
        <SimpleDialog
          title="checkpoints"
          lines={["No checkpoints yet.", "Checkpoints are created before runs and after changes."]}
          onClose={props.onClose}
        />
      }
    >
      <ListDialog
        title="checkpoints"
        items={items()}
        onSelect={(id) => {
          if (id === "__toggle__") {
            setShowAll((value) => !value)
            return
          }
          const checkpoint = store.checkpoints().find((item) => item.id === id)
          if (checkpoint) store.openDialog({ type: "rewind", checkpoint })
        }}
        onClose={props.onClose}
      />
    </Show>
  )
}

function RewindDialog(props: {
  checkpoint?: Checkpoint
  steps?: number
  label?: "undo" | "rewind"
  onClose: () => void
}) {
  const store = useStore()
  const theme = useTheme()
  const [loaded] = createResource(() => store.reloadCheckpoints().then(() => true))
  const target = () =>
    props.checkpoint ?? store.checkpoints().at(-1 - Math.max(1, props.steps ?? 1))
  const [preview, { refetch }] = createResource(
    () => loaded() && target()?.id,
    (id) => store.reviewChanges("restore", id).catch(() => null),
  )
  const ready = () => {
    const result = preview()
    const session = store.session()
    return (
      !!session &&
      !store.running() &&
      session.mode !== "plan" &&
      !preview.loading &&
      result?.scope === "restore" &&
      result.available &&
      !result.truncated &&
      result.base === target()?.id
    )
  }
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    } else if (key.name === "r") {
      key.stopPropagation()
      void refetch()
    } else if (key.name === "return" || key.name === "f") {
      key.stopPropagation()
      const checkpoint = target()
      if (!checkpoint || !ready()) return
      props.onClose()
      if (key.name === "f") void store.forkCheckpoint(checkpoint.id)
      else void store.rewind(checkpoint.id)
    }
  })
  return (
    <Modal title={props.label === "undo" ? "undo" : "restore workspace"} width={86} height={26}>
      <box flexDirection="column" gap={1}>
        <Notice warning>
          <text fg={theme.warning} wrapMode="word">
            Restores files only, not chat history. Later edits and uncommitted work may be
            overwritten.
          </text>
        </Notice>
        <Show when={target()} fallback={<text fg={theme.muted}>No checkpoint available.</text>}>
          {(checkpoint) => (
            <>
              <text fg={theme.text} wrapMode="word">
                {checkpointCaption(checkpoint(), store.messages())}
              </text>
              <text fg={theme.muted}>{localCheckpointTime(checkpoint().created_at)}</text>
              <Show
                when={preview()?.available && !preview.loading}
                fallback={
                  <text fg={theme.warning}>
                    {preview.loading || loaded.loading
                      ? "Loading file preview…"
                      : "Preview unavailable. Restore disabled."}
                  </text>
                }
              >
                <text
                  fg={theme.accent}
                >{`${preview()?.files.length ?? 0} tracked paths differ from this checkpoint`}</text>
                <For each={preview()?.files ?? []}>
                  {(file) => (
                    <text fg={theme.text} wrapMode="word">
                      {file.path}
                    </text>
                  )}
                </For>
                <Show when={preview()?.truncated}>
                  <text fg={theme.warning} wrapMode="word">
                    Preview incomplete or protected files omitted. Restore disabled.
                  </text>
                </Show>
              </Show>
            </>
          )}
        </Show>
        <text fg={theme.dim} wrapMode="word">
          Use Page Up and Page Down to review paths. Untracked files in the way may also be
          affected. Refresh after editing.
        </text>
        <text fg={ready() ? theme.accent : theme.muted} wrapMode="word">
          {ready()
            ? "Enter restores · f forks and restores · r refresh · Esc cancels"
            : "Restore unavailable · r refresh · Esc cancels"}
        </text>
      </box>
    </Modal>
  )
}

function MemoryDialog(props: { onClose: () => void }) {
  const store = useStore()
  const theme = useTheme()
  const [memory, { refetch }] = createResource(() => store.memory())
  const error = () => store.memoryError()
  const retry = () => {
    void refetch()
  }
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    } else if (key.name === "r" && !memory.loading && error()) {
      key.stopPropagation()
      retry()
    }
  })
  return (
    <Modal title="memory" width={90} height={28} onDismiss={props.onClose}>
      <box flexDirection="column" flexGrow={1}>
        <Show
          when={memory()}
          fallback={
            <Show
              when={!memory.loading && error() ? error() : null}
              fallback={<text fg={theme.dim}>Loading memory…</text>}
            >
              {(message) => <ResourceError message={message()} onRetry={retry} />}
            </Show>
          }
        >
          {(value) => (
            <>
              <SectionLabel>{`user · ${value().user.path}`}</SectionLabel>
              <text fg={theme.muted} wrapMode="word">
                {value().user.content || "(empty)"}
              </text>
              <SectionLabel>{`project · ${value().project.path}`}</SectionLabel>
              <text fg={theme.muted} wrapMode="word">
                {value().project.content || "(empty; run /init or edit .siwah/project.md)"}
              </text>
              <SectionLabel>{`quick · ${value().quick.path}`}</SectionLabel>
              <text fg={theme.muted} wrapMode="word">
                {value().quick.content || "(empty; use # note)"}
              </text>
            </>
          )}
        </Show>
        <box flexGrow={1} />
        <text fg={theme.dim}>
          {`${error() && !memory.loading ? "r retry · " : ""}Esc closes · /init fills project memory · # quick note · ask the agent to remember`}
        </text>
      </box>
    </Modal>
  )
}

function EscapeHint(props: { onClose: () => void }) {
  useKeyboard((key) => {
    if (key.name === "escape") {
      key.stopPropagation()
      props.onClose()
    }
  })
  return null
}
