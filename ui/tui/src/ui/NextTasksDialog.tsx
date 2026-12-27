import { TextAttributes } from "@opentui/core"
import { useKeyboard } from "@opentui/solid"
import { createEffect, createMemo, createSignal, For, on, onCleanup, onMount, Show } from "solid-js"
import type { TaskOutput, TaskView } from "../api/client"
import { sanitizeTerminalText } from "../terminalText"
import type { ThemeColor } from "../theme"
import { clipCells, relativeTime, windowStart } from "../util"
import { useDimensions, useStore, useTokens } from "./context"
import { floatBounds } from "./float"
import { Modal } from "./Modal"
import { elapsedLabel } from "./spark"

type Tone = "primary" | "secondary" | "tertiary" | "accent" | "success" | "warning" | "error"

type DetailRow = {
  text: string
  tone: Tone
  action?: () => void
  bold?: boolean
}

type StatusVisual = { glyph: string; label: string; tone: Tone }

const GRAPHEMES = new Intl.Segmenter(undefined, { granularity: "grapheme" })

const STATUS_VISUALS: Record<string, StatusVisual> = {
  pending: { glyph: "○", label: "pending", tone: "warning" },
  running: { glyph: "●", label: "running", tone: "accent" },
  completed: { glyph: "✓", label: "completed", tone: "success" },
  failed: { glyph: "✗", label: "failed", tone: "error" },
  cancelled: { glyph: "⊘", label: "cancelled", tone: "tertiary" },
}

function cleanInline(value: unknown): string {
  if (typeof value !== "string") return ""
  return sanitizeTerminalText(value).replace(/\s+/g, " ").trim()
}

function cleanBlock(value: unknown): string {
  if (typeof value !== "string") return ""
  return sanitizeTerminalText(value).replace(/\r\n?/g, "\n").trim()
}

function statusVisual(status: string): StatusVisual {
  const known = STATUS_VISUALS[status]
  if (known) return known
  return { glyph: "?", label: cleanInline(status) || "unknown", tone: "tertiary" }
}

function taskIsTerminal(status: string): boolean {
  return status === "completed" || status === "failed" || status === "cancelled"
}

function metadataOf(task: TaskView): Record<string, unknown> {
  const metadata = task.metadata
  return metadata && typeof metadata === "object" && !Array.isArray(metadata) ? metadata : {}
}

function metaString(metadata: Record<string, unknown>, key: string): string {
  const value = metadata[key]
  return typeof value === "string" ? cleanInline(value) : ""
}

function parseTime(value: string | null | undefined): number | null {
  if (!value) return null
  const ms = Date.parse(value)
  return Number.isNaN(ms) ? null : ms
}

function taskElapsed(task: TaskView, nowMs: number): string {
  const start = parseTime(task.started_at) ?? parseTime(task.created_at)
  if (start === null) return ""
  const end = taskIsTerminal(task.status)
    ? (parseTime(task.completed_at) ?? parseTime(task.updated_at) ?? nowMs)
    : nowMs
  return elapsedLabel(start, Math.max(start, end))
}

/** Hard-wrap by terminal cell width without collapsing indentation. */
function wrapHard(value: string, width: number): string[] {
  const max = Math.max(1, Math.floor(width))
  const clean = sanitizeTerminalText(value).replace(/\r\n?/g, "\n")
  const result: string[] = []
  for (const raw of clean.split("\n")) {
    if (!raw) {
      result.push("")
      continue
    }
    let line = ""
    let used = 0
    for (const part of GRAPHEMES.segment(raw)) {
      const segment = part.segment
      const size = Bun.stringWidth(segment)
      if (used > 0 && used + size > max) {
        result.push(line)
        line = segment
        used = size
      } else {
        line += segment
        used += size
      }
    }
    result.push(line)
  }
  return result.length > 0 ? result : [""]
}

function wrapWords(value: string, width: number): string[] {
  const max = Math.max(1, Math.floor(width))
  const clean = sanitizeTerminalText(value).replace(/\r\n?/g, "\n")
  const result: string[] = []
  for (const raw of clean.split("\n")) {
    if (!raw.trim()) {
      result.push("")
      continue
    }
    let line = ""
    for (const word of raw.trim().split(/\s+/)) {
      const candidate = line ? `${line} ${word}` : word
      if (Bun.stringWidth(candidate) <= max) {
        line = candidate
        continue
      }
      if (line) {
        result.push(line)
        line = ""
      }
      if (Bun.stringWidth(word) <= max) {
        line = word
        continue
      }
      const chunks = wrapHard(word, max)
      for (let index = 0; index < chunks.length - 1; index += 1) result.push(chunks[index] ?? "")
      line = chunks[chunks.length - 1] ?? ""
    }
    result.push(line)
  }
  return result.length > 0 ? result : [""]
}

function boundedWrap(value: string, width: number, maxLines: number): string[] {
  const lines = wrapWords(value, width)
  const limit = Math.max(1, maxLines)
  if (lines.length <= limit) return lines
  const kept = lines.slice(0, limit)
  const last = kept.length - 1
  kept[last] = clipCells([lines[last], ...lines.slice(limit)].join(" "), Math.max(1, width))
  return kept
}

function taskPreviewLines(task: TaskView | undefined): string[] {
  const value = sanitizeTerminalText(task?.output_preview ?? "").trimEnd()
  if (!value) return []
  return value.split("\n").slice(-4)
}

function taskReferenceSummary(task: TaskView | undefined): string {
  const reference = task?.output_reference ?? {}
  const parts: string[] = []
  if (typeof reference.kind === "string") parts.push(cleanInline(reference.kind))
  if (typeof reference.bytes === "number" && Number.isFinite(reference.bytes)) {
    parts.push(`${reference.bytes} bytes`)
  }
  if (reference.truncated === true) parts.push("truncated")
  return parts.join(" · ")
}

/** Next-layout Activity Inspector: compact overview, bounded detail, output paging. */
export function NextTasksDialog(props: { onClose: () => void }) {
  const store = useStore()
  const tokens = useTokens()
  const dimensions = useDimensions()
  const [selected, setSelected] = createSignal(0)
  const [view, setView] = createSignal<"tasks" | "output">("tasks")
  const [detailScroll, setDetailScroll] = createSignal(0)
  const [output, setOutput] = createSignal<TaskOutput | null>(null)
  const [outputText, setOutputText] = createSignal("")
  const [outputScroll, setOutputScroll] = createSignal(0)
  const [outputLoading, setOutputLoading] = createSignal(false)
  const [stopping, setStopping] = createSignal<string | null>(null)
  const [now, setNow] = createSignal(Date.now())

  const tasks = () => store.tasks()
  const selectedIndex = () => {
    const count = tasks().length
    if (count === 0) return 0
    return Math.max(0, Math.min(selected(), count - 1))
  }
  const selectedTask = (): TaskView | undefined => tasks()[selectedIndex()]

  const modalWidth = () =>
    Math.max(48, Math.min(110, Math.max(1, Math.floor(dimensions().width)) - 4))
  const modalHeight = () =>
    Math.max(14, Math.min(34, Math.max(1, Math.floor(dimensions().height)) - 6))
  const bounds = createMemo(() =>
    floatBounds(dimensions().width, dimensions().height, modalWidth(), modalHeight() + 2),
  )
  const contentWidth = () => Math.max(1, bounds().contentWidth)
  const bodyRows = () => Math.max(1, bounds().height - 5)
  const twoColumn = () => dimensions().width >= 100 && contentWidth() >= 84
  const overviewWidth = () =>
    twoColumn() ? Math.max(28, Math.min(46, Math.floor(contentWidth() * 0.42))) : contentWidth()
  const detailWidth = () =>
    Math.max(1, twoColumn() ? contentWidth() - overviewWidth() - 2 : contentWidth())

  const colorFor = (tone: Tone): ThemeColor => {
    switch (tone) {
      case "primary":
        return tokens.textPrimary
      case "accent":
        return tokens.accent
      case "success":
        return tokens.success
      case "warning":
        return tokens.warning
      case "error":
        return tokens.error
      case "tertiary":
        return tokens.textTertiary
      default:
        return tokens.textSecondary
    }
  }

  onMount(() => {
    const timer = setInterval(() => {
      if (store.dialog()?.type !== "tasks") return
      if (tasks().some((task) => !taskIsTerminal(task.status))) setNow(Date.now())
    }, 1_000)
    onCleanup(() => clearInterval(timer))
  })

  createEffect(() => {
    const count = tasks().length
    if (count === 0) setSelected(0)
    else setSelected((value) => Math.max(0, Math.min(count - 1, value)))
  })

  const taskDisplayName = (task: TaskView): string => {
    return metaString(metadataOf(task), "subagent") || cleanInline(task.type) || "task"
  }
  const parentTaskFor = (task: TaskView): TaskView | undefined => {
    if (!task.parent_session_id) return undefined
    return tasks().find(
      (item) => item.id !== task.id && item.child_session_id === task.parent_session_id,
    )
  }
  const parentHint = (task: TaskView): string => {
    const parentTask = parentTaskFor(task)
    if (parentTask) return cleanInline(parentTask.title) || cleanInline(parentTask.id)
    if (!task.parent_session_id) return ""
    if (task.parent_session_id === (store.session()?.id ?? "")) return ""
    return cleanInline(task.parent_session_id)
  }
  const parentRecord = (task: TaskView): string => {
    const parentTask = parentTaskFor(task)
    if (parentTask) {
      const visual = statusVisual(parentTask.status)
      const title = cleanInline(parentTask.title) || cleanInline(parentTask.id)
      return `${title} · ${cleanInline(parentTask.id)} · ${visual.label}`
    }
    if (!task.parent_session_id) return ""
    if (task.parent_session_id === (store.session()?.id ?? "")) return "current session"
    return cleanInline(task.parent_session_id)
  }

  const toolCall = createMemo(() => {
    const id = selectedTask()?.originating_tool_call_id
    if (!id) return undefined
    const messages = store.messages()
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const match = messages[index]?.toolCalls.find((call) => call.id === id)
      if (match) return match
    }
    return undefined
  })

  let outputRequest = 0

  const loadOutput = async (task: TaskView, append: boolean) => {
    if (append && outputLoading()) return
    const request = ++outputRequest
    setOutputLoading(true)
    try {
      const offset = append ? outputText().length : 0
      const result = await store.taskOutput(task.id, offset, 200_000)
      if (request !== outputRequest || !result) return
      if (!append) {
        setOutput(result)
        setOutputText(result.text.slice(0, 1_000_000))
        setOutputScroll(0)
      } else {
        setOutput(result)
        setOutputText((current) => (current + result.text).slice(0, 1_000_000))
      }
    } finally {
      if (request === outputRequest) setOutputLoading(false)
    }
  }
  const openOutput = (task: TaskView) => {
    outputRequest += 1
    setView("output")
    setOutput(null)
    setOutputText("")
    setOutputScroll(0)
    setOutputLoading(false)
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
      store.notify(`Task ${sanitizeTerminalText(task.id)} has no child transcript`, "info")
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
      store.notify(`Task ${sanitizeTerminalText(task.id)} is already ${task.status}`, "info")
      return
    }
    if (!task.cancel_supported) {
      store.notify(`Task ${sanitizeTerminalText(task.id)} cannot be cancelled`, "warning")
      return
    }
    setStopping(task.id)
    try {
      await store.cancelTask(task.id)
    } finally {
      setStopping(null)
    }
  }

  const footerText = createMemo(() => {
    if (view() === "output") {
      const current = output()
      const more = current && !current.complete ? " · m load more" : ""
      return `↑↓/PgUp/PgDn scroll · r reload${more} · Esc back`
    }
    const parts = [`${tasks().length ? selectedIndex() + 1 : 0}/${tasks().length}`]
    parts.push("↑↓ select", "Enter output")
    const task = selectedTask()
    if (task?.child_session_id) parts.push("t transcript")
    if (task && !taskIsTerminal(task.status) && task.cancel_supported) parts.push("c stop")
    parts.push("r refresh", "Esc close")
    return parts.join(" · ")
  })
  const footerLines = createMemo(() => boundedWrap(footerText(), contentWidth(), 3))
  const footerRows = () => Math.max(1, footerLines().length)
  const noticeRows = () => (view() === "tasks" && store.tasksError() ? 1 : 0)
  const mainRows = () => Math.max(1, bodyRows() - 1 - noticeRows() - footerRows())

  function overviewCapacity(): number {
    const rows = mainRows()
    if (twoColumn()) return Math.max(1, rows)
    if (rows <= 2) return 1
    return Math.max(1, Math.min(6, Math.floor(rows / 3)))
  }

  const detailCapacity = createMemo(() => {
    if (twoColumn()) return Math.max(1, mainRows())
    const shown = Math.min(tasks().length, overviewCapacity())
    return Math.max(0, mainRows() - shown - 1)
  })

  const emptyLines = createMemo(() =>
    boundedWrap(
      "No background agents or shell tasks yet. Background work appears here with progress, output, and transcript links.",
      contentWidth(),
      Math.max(1, mainRows()),
    ).map((line) => clipCells(line || " ", contentWidth())),
  )

  const detailRows = createMemo<DetailRow[]>(() => {
    const task = selectedTask()
    if (!task) return []
    const width = detailWidth()
    const rows: DetailRow[] = []
    const push = (text: string, tone: Tone = "secondary", extra: Partial<DetailRow> = {}) => {
      for (const line of wrapWords(text, width)) rows.push({ text: line, tone, ...extra })
    }
    const pushHard = (text: string, tone: Tone = "secondary") => {
      for (const line of wrapHard(text, width)) rows.push({ text: line, tone })
    }
    const action = (text: string, tone: Tone, run: () => void) => {
      rows.push({ text: clipCells(text, width), tone, action: run })
    }
    const visual = statusVisual(task.status)
    const metadata = metadataOf(task)
    const subagent = metaString(metadata, "subagent")
    const typeLabel = cleanInline(task.type) || "task"
    const agentLabel = subagent && subagent !== typeLabel ? `${typeLabel}/${subagent}` : typeLabel
    const elapsed = taskElapsed(task, now())
    const title = cleanInline(task.title) || "untitled task"

    push(title, "primary", { bold: true })
    const statusParts = [visual.label, agentLabel, cleanInline(task.id)]
    if (elapsed) statusParts.push(elapsed)
    push(`${visual.glyph} ${statusParts.join(" · ")}`, visual.tone)

    const progress = cleanInline(task.progress_message)
    if (progress) {
      const lower = progress.toLowerCase()
      const tone: Tone = lower.startsWith("waiting")
        ? "warning"
        : lower.startsWith("error")
          ? "error"
          : taskIsTerminal(task.status)
            ? "secondary"
            : "accent"
      push(`progress · ${progress}`, tone)
    }

    const description = cleanBlock(task.description)
    if (description) {
      push("assignment", "tertiary")
      push(description, "primary")
    }

    const error = cleanBlock(task.error)
    if (error) {
      push("error", "error")
      pushHard(error, "error")
    }

    if (typeof metadata.background === "boolean") {
      push(`mode · ${metadata.background ? "background" : "foreground"}`, "tertiary")
    }
    const planTask = metaString(metadata, "plan_task_id")
    if (planTask) push(`plan task · ${planTask}`, "tertiary")
    const jobId = metaString(metadata, "job_id")
    if (jobId) push(`job · ${jobId}`, "tertiary")
    const model = metaString(metadata, "model")
    if (model) push(`model · ${model}`, "tertiary")

    const origin = cleanInline(task.originating_tool_call_id)
    const nested = toolCall()
    if (nested) {
      const summary = cleanInline(nested.summary)
      const nestedStatus = cleanInline(nested.status)
      push(
        `tool · ${cleanInline(nested.name)} · ${nestedStatus}${summary ? ` · ${summary}` : ""}`,
        "tertiary",
      )
    } else if (origin) {
      push(`tool call · ${origin}`, "tertiary")
    }

    const reference = taskReferenceSummary(task)
    const preview = taskPreviewLines(task)
    if (reference || preview.length > 0) {
      push("output", "tertiary")
      if (reference) push(`reference · ${reference}`, "tertiary")
      if (preview.length > 0) {
        push("preview", "tertiary")
        for (const line of preview) pushHard(line || " ", "secondary")
      }
    }

    const parent = parentRecord(task)
    if (parent) push(`parent · ${parent}`, "tertiary")
    if (task.child_session_id) {
      push(`child session · ${cleanInline(task.child_session_id)}`, "tertiary")
      const children = tasks().filter(
        (item) => item.id !== task.id && item.parent_session_id === task.child_session_id,
      )
      for (const child of children) {
        const childVisual = statusVisual(child.status)
        const childTitle = cleanInline(child.title) || cleanInline(child.id)
        push(`child · ${childVisual.glyph} ${childVisual.label} · ${childTitle}`, "tertiary")
      }
    }

    push("timeline", "tertiary")
    const created = relativeTime(task.created_at)
    if (created) push(`created · ${created}`, "tertiary")
    if (task.started_at) {
      const started = relativeTime(task.started_at)
      if (started) push(`started · ${started}`, "tertiary")
    }
    const updatedDistinct =
      Boolean(task.updated_at) &&
      task.updated_at !== task.created_at &&
      task.updated_at !== task.started_at &&
      task.updated_at !== task.completed_at
    if (updatedDistinct) {
      const updated = relativeTime(task.updated_at)
      if (updated) push(`updated · ${updated}`, "tertiary")
    }
    if (task.completed_at) {
      const completed = relativeTime(task.completed_at)
      if (completed) push(`${visual.label} · ${completed}`, "tertiary")
    } else if (taskIsTerminal(task.status)) {
      const finished = relativeTime(task.updated_at)
      if (finished) push(`${visual.label} · ${finished}`, "tertiary")
    }
    const recovery = metadata.recovery
    if (recovery && typeof recovery === "object" && !Array.isArray(recovery)) {
      const record = recovery as Record<string, unknown>
      const actionText = cleanInline(record.action) || "recovered"
      const from = cleanInline(record.from_status)
      const atRaw = typeof record.at === "string" ? record.at : ""
      const at = atRaw ? relativeTime(atRaw) || cleanInline(atRaw) : ""
      const detail = [actionText, from ? `from ${from}` : "", at].filter(Boolean).join(" · ")
      if (detail) push(`recovery · ${detail}`, "warning")
    }

    action("▸ view full output · Enter", "accent", () => openOutput(task))
    if (task.child_session_id) {
      action("▸ open transcript · t", "accent", () => openTranscript(task))
    }
    if (stopping() === task.id) {
      push(`stopping task ${cleanInline(task.id)}…`, "warning")
    } else if (taskIsTerminal(task.status)) {
      push("task finished", "tertiary")
    } else if (task.cancel_supported) {
      action("◼ stop task · c", "warning", () => void stopSelected())
    } else {
      push("this task cannot be cancelled", "tertiary")
    }
    return rows
  })

  const detailScrollMax = () => {
    const total = detailRows().length
    const capacity = detailCapacity()
    if (capacity < 2 || total <= capacity) return 0
    return Math.max(0, total - (capacity - 1))
  }
  const detailWindow = createMemo(() => {
    const all = detailRows()
    const capacity = detailCapacity()
    if (capacity <= 0) return { lines: [] as DetailRow[], indicator: "", click: undefined }
    if (all.length <= capacity) return { lines: all, indicator: "", click: undefined }
    if (capacity === 1) return { lines: all.slice(0, 1), indicator: "", click: undefined }
    const slots = capacity - 1
    const max = Math.max(0, all.length - slots)
    const start = Math.max(0, Math.min(detailScroll(), max))
    const lines = all.slice(start, start + slots)
    const before = start
    const after = Math.max(0, all.length - (start + slots))
    const parts: string[] = []
    if (before > 0) parts.push(`↑ ${before} earlier`)
    if (after > 0) parts.push(`↓ ${after} more`)
    parts.push("[ ] scroll")
    const shift =
      after > 0
        ? () => setDetailScroll(Math.min(max, start + slots))
        : () => setDetailScroll(Math.max(0, start - slots))
    return {
      lines,
      indicator: clipCells(parts.join(" · "), detailWidth()),
      click: shift,
    }
  })
  const scrollDetail = (delta: number) => {
    setDetailScroll((value) => Math.max(0, Math.min(detailScrollMax(), value + Math.round(delta))))
  }
  createEffect(
    on(
      () => selectedTask()?.id,
      () => setDetailScroll(0),
    ),
  )
  createEffect(() => {
    const max = detailScrollMax()
    setDetailScroll((value) => Math.min(value, max))
  })

  const outputDisplay = createMemo(() => {
    const current = output()
    if (!current) return []
    if (current.available) {
      const raw = outputText().replace(/\n$/, "")
      if (!raw) return []
      const lines: string[] = []
      for (const rawLine of raw.split("\n")) {
        const line = sanitizeTerminalText(rawLine)
        if (Bun.stringWidth(line) <= contentWidth()) lines.push(line)
        else lines.push(...wrapHard(line, contentWidth()))
      }
      return lines
    }
    const preview = sanitizeTerminalText(current.preview ?? "").trimEnd()
    if (!preview) return []
    return wrapWords(preview, contentWidth())
  })
  const outputViewport = () => Math.max(1, mainRows())
  const maxOutputScroll = () => Math.max(0, outputDisplay().length - outputViewport())
  const visibleOutput = createMemo(() => {
    const start = Math.max(0, Math.min(outputScroll(), maxOutputScroll()))
    return outputDisplay()
      .slice(start, start + outputViewport())
      .map((line) => clipCells(line || " ", contentWidth()))
  })
  const scrollOutput = (delta: number) => {
    setOutputScroll((value) => Math.max(0, Math.min(maxOutputScroll(), value + delta)))
  }
  createEffect(() => {
    const max = maxOutputScroll()
    setOutputScroll((value) => Math.min(value, max))
  })

  const outputHeader = () => {
    const task = selectedTask()
    if (!task) return "No task selected."
    const current = output()
    const parts = [cleanInline(task.id), cleanInline(task.status)]
    if (current?.kind) parts.push(cleanInline(current.kind))
    if (current) parts.push(`${current.bytes} bytes`)
    if (current?.truncated) parts.push("truncated")
    return parts.join(" · ")
  }

  const headerSummary = () => {
    const items = tasks()
    const running = items.filter((task) => task.status === "running").length
    const parts = [`${items.length} ${items.length === 1 ? "task" : "tasks"}`]
    if (running > 0) parts.push(`${running} running`)
    if (stopping()) parts.push(`stopping ${cleanInline(stopping())}…`)
    if (store.tasksLoading()) parts.push("refreshing…")
    return parts.join(" · ")
  }

  const visibleTasks = createMemo(() => {
    const items = tasks()
    if (items.length === 0) return []
    const capacity = overviewCapacity()
    const start = windowStart(selectedIndex(), items.length, capacity)
    return items
      .slice(start, start + capacity)
      .map((task, offset) => ({ task, index: start + offset }))
  })
  const overviewRow = (task: TaskView, width: number, active: boolean) => {
    const inner = Math.max(1, width)
    const visual = statusVisual(task.status)
    const name = taskDisplayName(task)
    const description = cleanInline(task.title) || cleanInline(task.description)
    const prefix = inner >= 4 ? (active ? "› " : "  ") : ""
    const glyphPart = inner >= 8 ? `${visual.glyph} ` : inner >= 2 ? visual.glyph : ""
    const fixed = Bun.stringWidth(prefix) + Bun.stringWidth(glyphPart)
    const elapsed = inner >= 32 ? taskElapsed(task, now()) : ""
    const parent = inner >= 64 ? parentHint(task) : ""
    const tailParts: string[] = []
    if (elapsed) tailParts.push(clipCells(elapsed, 8))
    if (parent) tailParts.push(`↳ ${clipCells(parent, 16)}`)
    const tailText = (parts: string[]) => (parts.length > 0 ? ` · ${parts.join(" · ")}` : "")
    while (tailParts.length > 0 && fixed + Bun.stringWidth(tailText(tailParts)) + 4 > inner) {
      tailParts.pop()
    }
    const tail = tailText(tailParts)
    const budget = Math.max(0, inner - fixed - Bun.stringWidth(tail))
    const composition = `${name}${description && description !== name ? ` · ${description}` : ""}`
    return {
      prefix,
      glyphPart,
      text: budget > 0 ? clipCells(composition, budget) : "",
      tail,
      tone: visual.tone,
    }
  }

  const renderOverview = () => (
    <For each={visibleTasks()}>
      {(entry) => {
        const active = () => entry.index === selectedIndex()
        const row = () => overviewRow(entry.task, overviewWidth(), active())
        return (
          <box
            flexDirection="row"
            height={1}
            width={overviewWidth()}
            flexShrink={0}
            minWidth={0}
            backgroundColor={active() ? tokens.selection : undefined}
            onMouseDown={(event) => {
              event.stopPropagation()
              if (event.button === 0) setSelected(entry.index)
            }}
          >
            <Show when={row().prefix}>
              <text fg={tokens.accent} wrapMode="none">
                {row().prefix}
              </text>
            </Show>
            <Show when={row().glyphPart}>
              <text fg={colorFor(row().tone)} wrapMode="none">
                {row().glyphPart}
              </text>
            </Show>
            <Show when={row().text}>
              <text fg={active() ? tokens.textPrimary : tokens.textSecondary} wrapMode="none">
                {row().text}
              </text>
            </Show>
            <Show when={row().tail}>
              <text fg={tokens.textTertiary} wrapMode="none">
                {row().tail}
              </text>
            </Show>
          </box>
        )
      }}
    </For>
  )

  const renderDetail = () => (
    <box
      flexDirection="column"
      width={detailWidth()}
      minWidth={0}
      onMouseScroll={(event) => {
        event.stopPropagation()
        const direction = event.scroll?.direction
        if (direction !== "up" && direction !== "down") return
        const step = Math.max(1, Math.abs(Math.round(event.scroll?.delta ?? 1)))
        scrollDetail(direction === "up" ? -step : step)
      }}
    >
      <For each={detailWindow().lines}>
        {(row) => (
          <box
            height={1}
            width={detailWidth()}
            flexShrink={0}
            minWidth={0}
            onMouseDown={
              row.action
                ? (event) => {
                    event.stopPropagation()
                    if (event.button === 0) row.action?.()
                  }
                : undefined
            }
          >
            <text
              fg={colorFor(row.tone)}
              attributes={row.bold ? TextAttributes.BOLD : undefined}
              wrapMode="none"
            >
              {clipCells(row.text || " ", detailWidth())}
            </text>
          </box>
        )}
      </For>
      <Show when={detailWindow().indicator}>
        <box
          height={1}
          width={detailWidth()}
          flexShrink={0}
          minWidth={0}
          onMouseDown={(event) => {
            event.stopPropagation()
            if (event.button === 0) detailWindow().click?.()
          }}
        >
          <text fg={tokens.accent} wrapMode="none">
            {detailWindow().indicator}
          </text>
        </box>
      </Show>
    </box>
  )

  useKeyboard((key) => {
    if (store.dialog()?.type !== "tasks" || key.ctrl || key.meta) return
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
      setSelected(Math.max(0, selectedIndex() - 1))
    } else if (key.name === "down" || key.name === "j") {
      key.stopPropagation()
      setSelected(Math.min(Math.max(0, tasks().length - 1), selectedIndex() + 1))
    } else if (key.name === "pageup") {
      key.stopPropagation()
      setSelected(Math.max(0, selectedIndex() - Math.max(1, overviewCapacity())))
    } else if (key.name === "pagedown") {
      key.stopPropagation()
      const step = Math.max(1, overviewCapacity())
      setSelected(Math.min(Math.max(0, tasks().length - 1), selectedIndex() + step))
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
    } else if (key.name === "[") {
      key.stopPropagation()
      scrollDetail(-Math.max(1, detailCapacity() - 1))
    } else if (key.name === "]") {
      key.stopPropagation()
      scrollDetail(Math.max(1, detailCapacity() - 1))
    }
  })

  return (
    <Modal
      title={view() === "output" ? "task output" : "activity inspector"}
      width={modalWidth()}
      height={modalHeight()}
      scrollable={false}
      escapeCloses={false}
      onClose={props.onClose}
    >
      <box flexDirection="column" width="100%" minWidth={0} gap={0}>
        <Show
          when={view() === "output"}
          fallback={
            <>
              <box flexDirection="row" gap={1} height={1} minWidth={0} flexShrink={0}>
                <text fg={tokens.accent} attributes={TextAttributes.BOLD} wrapMode="none">
                  activity
                </text>
                <text fg={tokens.textSecondary} wrapMode="none" flexGrow={1} minWidth={0}>
                  {clipCells(headerSummary(), Math.max(1, contentWidth() - 9))}
                </text>
              </box>
              <Show when={store.tasksError()}>
                <text fg={tokens.error} wrapMode="none">
                  {clipCells(`Error: ${cleanInline(store.tasksError())}`, contentWidth())}
                </text>
              </Show>
              <Show
                when={tasks().length > 0}
                fallback={
                  <box flexDirection="column" width="100%" minWidth={0}>
                    <For each={emptyLines()}>
                      {(line) => (
                        <text fg={tokens.textTertiary} wrapMode="none">
                          {line}
                        </text>
                      )}
                    </For>
                  </box>
                }
              >
                <Show
                  when={twoColumn()}
                  fallback={
                    <box flexDirection="column" width="100%" minWidth={0}>
                      <box flexDirection="column" width={overviewWidth()} minWidth={0}>
                        {renderOverview()}
                      </box>
                      <Show when={detailCapacity() > 0}>
                        <text wrapMode="none"> </text>
                        {renderDetail()}
                      </Show>
                    </box>
                  }
                >
                  <box flexDirection="row" gap={2} minWidth={0} width={contentWidth()}>
                    <box flexDirection="column" width={overviewWidth()} minWidth={0}>
                      {renderOverview()}
                    </box>
                    <box flexDirection="column" width={detailWidth()} minWidth={0}>
                      {renderDetail()}
                    </box>
                  </box>
                </Show>
              </Show>
            </>
          }
        >
          <box flexDirection="row" height={1} minWidth={0} flexShrink={0}>
            <text fg={tokens.textSecondary} wrapMode="none">
              {clipCells(outputHeader(), contentWidth())}
            </text>
          </box>
          <Show
            when={!outputLoading() || Boolean(output())}
            fallback={
              <text fg={tokens.textTertiary} wrapMode="none">
                {clipCells("Loading task output…", contentWidth())}
              </text>
            }
          >
            <Show
              when={outputDisplay().length > 0}
              fallback={
                <text fg={tokens.textTertiary} wrapMode="none">
                  {clipCells(
                    output()
                      ? "No output has been captured for this task yet."
                      : "Task output is unavailable.",
                    contentWidth(),
                  )}
                </text>
              }
            >
              <For each={visibleOutput()}>
                {(line) => (
                  <text fg={tokens.textPrimary} wrapMode="none">
                    {line}
                  </text>
                )}
              </For>
            </Show>
          </Show>
        </Show>
        <For each={footerLines()}>
          {(line) => (
            <text fg={tokens.textTertiary} wrapMode="none">
              {clipCells(line || " ", contentWidth())}
            </text>
          )}
        </For>
      </box>
    </Modal>
  )
}
