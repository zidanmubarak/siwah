import { boundTail, sanitizeTerminalText } from "./terminalText"
import { toolCallSummary } from "./util"

export type ActorToolStatus = "running" | "ok" | "error" | "cancelled" | "skipped"

export type ActorEvent =
  | { kind: "message"; id: string; text: string; done: boolean }
  | {
      kind: "tool"
      id: string
      name: string
      summary: string
      status: ActorToolStatus
      output?: string
      error?: string
      durationMs?: number
      edited?: boolean
    }
  | {
      kind: "job"
      id: string
      status: string
      command?: string
      lines: number
      exitCode?: number | null
      outputTail?: string
    }
  | { kind: "diff"; path: string; patch: string }
  | { kind: "notice"; tone: "info" | "warning" | "error"; text: string }

export const ACTOR_EVENT_LIMIT = 80
export const ACTOR_REPORT_LIMIT = 32_000

const ACTOR_MESSAGE_LIMIT = 12_000
const ACTOR_TOOL_OUTPUT_LIMIT = 4_000
const ACTOR_JOB_TAIL_LIMIT = 4_000
const ACTOR_DIFF_LIMIT = 12_000
const ACTOR_NOTICE_LIMIT = 2_000
const ACTOR_SUMMARY_LIMIT = 500
const ACTOR_TOOL_NAME_LIMIT = 80
const ACTIVE_STATUSES = new Set(["running", "pending"])

type MessageEvent = Extract<ActorEvent, { kind: "message" }>
type ToolEvent = Extract<ActorEvent, { kind: "tool" }>
type JobEvent = Extract<ActorEvent, { kind: "job" }>
type NoticeTone = Extract<ActorEvent, { kind: "notice" }>["tone"]

function cleanString(value: unknown): string {
  return typeof value === "string" ? sanitizeTerminalText(value) : ""
}

function cleanPrefix(value: unknown, limit: number): string {
  const clean = cleanString(value)
  return clean.length > limit ? clean.slice(0, limit) : clean
}

function cleanTail(value: unknown, limit: number): string {
  return boundTail(cleanString(value), limit)
}

function finiteNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined
}

function integer(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isInteger(value) ? value : fallback
}

function singleLine(value: unknown, limit: number): string {
  const raw = typeof value === "string" ? value : value == null ? "" : String(value)
  return sanitizeTerminalText(raw).replace(/\s+/g, " ").trim().slice(0, limit)
}

function toolStatus(value: unknown): ActorToolStatus {
  switch (value) {
    case "running":
    case "ok":
    case "error":
    case "cancelled":
    case "skipped":
      return value
    case "finished":
      return "ok"
    default:
      return "error"
  }
}

function toolName(value: unknown, fallback = "Tool"): string {
  return cleanPrefix(value, ACTOR_TOOL_NAME_LIMIT) || fallback
}

function formatToolSummary(name: string, value: unknown): string | undefined {
  if (typeof value !== "string") return undefined
  const summary = toolCallSummary(name, sanitizeTerminalText(value))
  return cleanPrefix(summary, ACTOR_SUMMARY_LIMIT)
}

function nextToolSummary(
  name: string,
  data: Record<string, unknown>,
  existing?: ToolEvent,
): string {
  if (
    "arguments_summary" in data &&
    data.arguments_summary !== null &&
    data.arguments_summary !== undefined
  ) {
    return formatToolSummary(name, data.arguments_summary) ?? ""
  }
  return existing?.summary ?? ""
}

function noticeTone(value: unknown): NoticeTone {
  return value === "warning" || value === "error" || value === "info" ? value : "info"
}

function appendEvent(events: readonly ActorEvent[], event: ActorEvent): ActorEvent[] {
  return pruneActorEvents([...events, event])
}

function replaceEvent(
  events: readonly ActorEvent[],
  index: number,
  event: ActorEvent,
): ActorEvent[] {
  const next = events.slice()
  next[index] = event
  return pruneActorEvents(next)
}

function findEvent(events: readonly ActorEvent[], kind: ActorEvent["kind"], id: string): number {
  return events.findIndex((event) => event.kind === kind && "id" in event && event.id === id)
}

export function pruneActorEvents(events: readonly ActorEvent[]): ActorEvent[] {
  const next = events.slice()
  if (next.length <= ACTOR_EVENT_LIMIT) return next
  let lastMessage = -1
  for (let index = 0; index < next.length; index += 1) {
    if (next[index]?.kind === "message") lastMessage = index
  }
  const active = new Set<number>()
  for (let index = 0; index < next.length; index += 1) {
    const event = next[index]
    if ((event?.kind === "tool" || event?.kind === "job") && ACTIVE_STATUSES.has(event.status)) {
      active.add(index)
    }
  }
  const excess = next.length - ACTOR_EVENT_LIMIT
  const dropped = new Set<number>()
  const dropOldest = (predicate: (index: number, event: ActorEvent) => boolean) => {
    for (let index = 0; index < next.length && dropped.size < excess; index += 1) {
      const event = next[index]
      if (!event || dropped.has(index) || !predicate(index, event)) continue
      dropped.add(index)
    }
  }
  // Keep Markdown messages ahead of old tool/job/diff/notice rows.
  dropOldest((index, event) => !active.has(index) && event.kind !== "message")
  dropOldest((index, event) => event.kind === "message" && index !== lastMessage)
  dropOldest(() => true)
  return next.filter((_, index) => !dropped.has(index))
}

export function settleActorEvents(events: readonly ActorEvent[], status: string): ActorEvent[] {
  let toolStatus: ActorToolStatus | null = null
  let jobStatus: string | null = null
  if (status === "cancelled" || status === "canceled" || status === "killed") {
    toolStatus = "cancelled"
    jobStatus = "cancelled"
  } else if (status === "error" || status === "failed") {
    toolStatus = "error"
    jobStatus = "failed"
  } else if (
    status === "completed" ||
    status === "ok" ||
    status === "done" ||
    status === "finished"
  ) {
    toolStatus = "ok"
    jobStatus = "completed"
  } else {
    return events.slice()
  }
  let changed = false
  const settled = events.map((event) => {
    if (event.kind === "message") {
      if (event.done) return event
      changed = true
      return { ...event, done: true }
    }
    if (event.kind === "tool") {
      if (!toolStatus || !ACTIVE_STATUSES.has(event.status)) return event
      changed = true
      return { ...event, status: toolStatus }
    }
    if (event.kind === "job") {
      if (!jobStatus || !ACTIVE_STATUSES.has(event.status)) return event
      changed = true
      return { ...event, status: jobStatus }
    }
    return event
  })
  return changed ? settled : events.slice()
}

function normalizeMessage(raw: Record<string, unknown>): MessageEvent | null {
  const id = cleanString(raw.id ?? raw.message_id)
  if (!id) return null
  return {
    kind: "message",
    id,
    text: cleanPrefix(raw.text, ACTOR_MESSAGE_LIMIT),
    done: raw.done === true,
  }
}

function normalizeTool(raw: Record<string, unknown>): ToolEvent | null {
  const id = cleanString(raw.id ?? raw.tool_call_id)
  if (!id) return null
  const name = toolName(raw.name)
  const summary = formatToolSummary(name, raw.summary ?? raw.arguments_summary) ?? ""
  const event: ToolEvent = {
    kind: "tool",
    id,
    name,
    summary,
    status: toolStatus(raw.status),
  }
  if (typeof raw.output === "string") {
    event.output = cleanPrefix(raw.output, ACTOR_TOOL_OUTPUT_LIMIT)
  }
  if (typeof raw.error === "string" && raw.error) {
    event.error = cleanPrefix(raw.error, ACTOR_TOOL_OUTPUT_LIMIT)
  }
  const duration = finiteNumber(raw.durationMs) ?? finiteNumber(raw.duration_ms)
  if (duration !== undefined) event.durationMs = duration
  if (typeof raw.edited === "boolean") event.edited = raw.edited
  return event
}

function normalizeJob(raw: Record<string, unknown>): JobEvent | null {
  const id = cleanString(raw.id ?? raw.tool_call_id)
  if (!id) return null
  const status = cleanString(raw.status) || "running"
  const lines = finiteNumber(raw.lines ?? raw.lines_read) ?? 0
  const event: JobEvent = { kind: "job", id, status, lines }
  const command = cleanPrefix(raw.command, ACTOR_SUMMARY_LIMIT)
  if (command) event.command = command
  const rawExit =
    "exitCode" in raw ? raw.exitCode : "exit_code" in raw ? raw.exit_code : raw.returncode
  if (typeof rawExit === "number" && Number.isFinite(rawExit)) event.exitCode = rawExit
  else if (rawExit === null) event.exitCode = null
  const rawTail = "output_tail" in raw ? raw.output_tail : raw.outputTail
  if (typeof rawTail === "string") event.outputTail = cleanTail(rawTail, ACTOR_JOB_TAIL_LIMIT)
  return event
}

export function normalizeActorEvents(value: unknown): ActorEvent[] {
  if (!Array.isArray(value)) return []
  const events: ActorEvent[] = []
  for (const entry of value) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue
    const raw = entry as Record<string, unknown>
    let event: ActorEvent | null = null
    if (raw.kind === "message") {
      event = normalizeMessage(raw)
    } else if (raw.kind === "tool") {
      event = normalizeTool(raw)
    } else if (raw.kind === "job") {
      event = normalizeJob(raw)
    } else if (raw.kind === "diff") {
      event = {
        kind: "diff",
        path: cleanPrefix(raw.path, ACTOR_SUMMARY_LIMIT),
        patch: cleanPrefix(raw.patch, ACTOR_DIFF_LIMIT),
      }
    } else if (raw.kind === "notice") {
      event = {
        kind: "notice",
        tone: noticeTone(raw.tone),
        text: cleanPrefix(raw.text, ACTOR_NOTICE_LIMIT),
      }
    }
    if (event) events.push(event)
  }
  return pruneActorEvents(events)
}

function applyMessageEvent(
  events: readonly ActorEvent[],
  type: string,
  data: Record<string, unknown>,
): ActorEvent[] {
  const id = cleanString(data.message_id)
  if (!id) return pruneActorEvents(events)
  const index = findEvent(events, "message", id)
  const existing = index >= 0 ? (events[index] as MessageEvent) : undefined
  if (type === "message.start") {
    if (data.role !== "assistant") return pruneActorEvents(events)
    if (!existing) {
      return appendEvent(events, { kind: "message", id, text: "", done: false })
    }
    return replaceEvent(events, index, { ...existing, done: false })
  }
  if (type === "message.delta") {
    const chunk = cleanString(data.text)
    const previous = existing?.text ?? ""
    const text = cleanPrefix(previous + chunk, ACTOR_MESSAGE_LIMIT)
    if (!existing) {
      return appendEvent(events, { kind: "message", id, text, done: false })
    }
    return replaceEvent(events, index, { ...existing, text })
  }
  if (!existing) return pruneActorEvents(events)
  if (type === "message.end") {
    return replaceEvent(events, index, { ...existing, done: true })
  }
  if (type === "message.reset") {
    return replaceEvent(events, index, { ...existing, text: "", done: false })
  }
  return pruneActorEvents(events)
}

function applyToolEvent(
  events: readonly ActorEvent[],
  type: string,
  data: Record<string, unknown>,
): ActorEvent[] {
  const id = cleanString(data.tool_call_id ?? data.id)
  if (!id) return pruneActorEvents(events)
  const index = findEvent(events, "tool", id)
  const existing = index >= 0 ? (events[index] as ToolEvent) : undefined
  const name = toolName(data.name, existing?.name || "Tool")
  if (type === "tool.start") {
    const event: ToolEvent = {
      ...existing,
      kind: "tool",
      id,
      name,
      summary: nextToolSummary(name, data, existing),
      status: "running",
    }
    return index >= 0 ? replaceEvent(events, index, event) : appendEvent(events, event)
  }
  if (type === "tool.progress") {
    const chunk = cleanString(data.chunk)
    if (!chunk) return pruneActorEvents(events)
    if (!existing) {
      return appendEvent(events, {
        kind: "tool",
        id,
        name,
        summary: "",
        status: "running",
        output: cleanPrefix(chunk, ACTOR_TOOL_OUTPUT_LIMIT),
      })
    }
    return replaceEvent(events, index, {
      ...existing,
      output: cleanPrefix((existing.output ?? "") + chunk, ACTOR_TOOL_OUTPUT_LIMIT),
    })
  }
  if (type !== "tool.end") return pruneActorEvents(events)
  const event: ToolEvent = {
    ...existing,
    kind: "tool",
    id,
    name,
    summary: nextToolSummary(name, data, existing),
    status: toolStatus(data.status),
  }
  if (typeof data.output === "string") {
    event.output = cleanPrefix(data.output, ACTOR_TOOL_OUTPUT_LIMIT)
  }
  if (typeof data.error === "string" && data.error) {
    event.error = cleanPrefix(data.error, ACTOR_TOOL_OUTPUT_LIMIT)
  }
  const duration = finiteNumber(data.durationMs) ?? finiteNumber(data.duration_ms)
  if (duration !== undefined) event.durationMs = duration
  if (typeof data.edited === "boolean") event.edited = data.edited
  return index >= 0 ? replaceEvent(events, index, event) : appendEvent(events, event)
}

function applyJobEvent(
  events: readonly ActorEvent[],
  type: string,
  data: Record<string, unknown>,
): ActorEvent[] {
  const id = cleanString(data.id ?? data.tool_call_id)
  if (!id) return pruneActorEvents(events)
  const index = findEvent(events, "job", id)
  const existing = index >= 0 ? (events[index] as JobEvent) : undefined
  const defaultStatus = type === "job.completed" ? "completed" : "running"
  const status = cleanString(data.status) || existing?.status || defaultStatus
  let lines = existing?.lines ?? 0
  if ("lines_read" in data) lines = finiteNumber(data.lines_read) ?? 0
  else if (finiteNumber(data.lines) !== undefined) lines = finiteNumber(data.lines) ?? lines
  const event: JobEvent = {
    ...existing,
    kind: "job",
    id,
    status,
    lines,
  }
  if (typeof data.command === "string") {
    const command = cleanPrefix(data.command, ACTOR_SUMMARY_LIMIT)
    if (command) event.command = command
  }
  const rawExit =
    "returncode" in data
      ? data.returncode
      : "exit_code" in data
        ? data.exit_code
        : "exitCode" in data
          ? data.exitCode
          : undefined
  if (typeof rawExit === "number" && Number.isFinite(rawExit)) event.exitCode = rawExit
  else if (rawExit === null) event.exitCode = null
  const rawTail =
    "output_tail" in data ? data.output_tail : "outputTail" in data ? data.outputTail : undefined
  if (typeof rawTail === "string") {
    event.outputTail = cleanTail(rawTail, ACTOR_JOB_TAIL_LIMIT)
  }
  return index >= 0 ? replaceEvent(events, index, event) : appendEvent(events, event)
}

function attributionNotice(
  type: string,
  data: Record<string, unknown>,
): { tone: NoticeTone; text: string } | null {
  if (type === "permission.request") {
    const tool = singleLine(data.tool, ACTOR_TOOL_NAME_LIMIT) || "tool"
    const preview = singleLine(data.preview, 200)
    return {
      tone: "warning",
      text: `Permission requested: ${tool}${preview ? ` · ${preview}` : ""}`,
    }
  }
  if (type === "permission.resolved") {
    const decision = singleLine(data.decision, 80)
    const reason = singleLine(data.reason, 200)
    const detail = [decision, reason].filter(Boolean).join(" · ")
    return {
      tone: "info",
      text: `Permission resolved${detail ? ` · ${detail}` : ""}`,
    }
  }
  if (type === "question.request") {
    const header = singleLine(data.header, 400)
    const question = singleLine(data.question, 400)
    const label = [header, question].filter(Boolean).join(" · ").slice(0, 400)
    return {
      tone: "warning",
      text: `Question requested: ${label}`.trimEnd(),
    }
  }
  if (type === "question.resolved") {
    const reason = singleLine(data.reason, 200)
    return {
      tone: "info",
      text: `Question resolved${reason ? ` · ${reason}` : ""}`,
    }
  }
  return null
}

function appendNotice(events: readonly ActorEvent[], tone: NoticeTone, text: string): ActorEvent[] {
  return appendEvent(events, {
    kind: "notice",
    tone,
    text: cleanPrefix(text, ACTOR_NOTICE_LIMIT),
  })
}

export function applyActorEvent(
  events: readonly ActorEvent[],
  type: string,
  data: Record<string, unknown>,
): ActorEvent[] {
  if (
    type === "message.start" ||
    type === "message.delta" ||
    type === "message.end" ||
    type === "message.reset"
  ) {
    return applyMessageEvent(events, type, data)
  }
  if (type === "tool.start" || type === "tool.progress" || type === "tool.end") {
    return applyToolEvent(events, type, data)
  }
  if (type === "job.started" || type === "job.progress" || type === "job.completed") {
    return applyJobEvent(events, type, data)
  }
  if (type === "diff") {
    return appendEvent(events, {
      kind: "diff",
      path: cleanPrefix(data.path, ACTOR_SUMMARY_LIMIT),
      patch: cleanPrefix(data.patch, ACTOR_DIFF_LIMIT),
    })
  }
  if (type === "error") {
    const message =
      typeof data.message === "string" && data.message
        ? data.message
        : typeof data.code === "string" && data.code
          ? data.code
          : "Error"
    return appendNotice(events, "error", message)
  }
  if (type === "budget.extended") {
    return appendNotice(events, "warning", `Budget extended to ${integer(data.new_limit)} steps`)
  }
  const notice = attributionNotice(type, data)
  if (notice) return appendNotice(events, notice.tone, notice.text)
  return pruneActorEvents(events)
}
