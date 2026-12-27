/**
 * TUI state and SSE reducer. Components read signals; all network mutations go
 * through this class so reconnect, permission, and usage behavior stay in one
 * place.
 */

import { createSignal } from "solid-js"
import { actorText, appendActorTrace, boundedActorText, childTrace } from "./actorActivity"
import {
  ACTOR_REPORT_LIMIT,
  type ActorEvent,
  applyActorEvent,
  normalizeActorEvents,
  settleActorEvents,
} from "./actorEvents"
import {
  ApiError,
  type AuthStatus,
  type BranchSummary,
  type ChatMessage,
  type Checkpoint,
  type ContextBreakdown,
  type EventEnvelope,
  type ExportFormat,
  errorSuggestion,
  type McpServerStatus,
  type MemoryView,
  type MessageAttachment,
  type Meta,
  type ModelCatalog,
  type PermissionChoice,
  type PlanView,
  type QuestionRequest,
  type RuntimeConfig,
  resolveRuntime,
  resolveRuntimeFromFile,
  type Session,
  SiwahApi,
  type SkillContent,
  type SkillList,
  SUPPORTED_PROTOCOL,
  type TaskOutput,
  type TaskView,
  type TeamBoard,
  type UpdateStatus,
  type Usage,
} from "./api/client"
import { type BackgroundResultDisplay, parseBackgroundResult } from "./backgroundResult"
import {
  BUDDY_DISABLED_MESSAGE,
  BUDDY_REPLY_LIMIT,
  type BuddyErrorInfo,
  BuddyNotifier,
  type BuddyTurn,
  buddyErrorInfo,
  buddyEventNotification,
  buddyStatusFromMeta,
  buildBuddyRequest,
  clipBuddyText,
  MAX_BUDDY_TURNS,
} from "./buddy"
import { renderCommandBody } from "./commands"
import { saveTheme } from "./config"
import { toastDuration } from "./flow"
import {
  boundTail,
  createTerminalStreamSanitizer,
  sanitizeTerminalText,
  type TerminalStreamSanitizer,
} from "./terminalText"
import { resolveTheme, type Theme, type ThemeColor, type ThemeName } from "./theme"
import { contextPercentLabel } from "./ui/pulse"
import { MAX_LIVE_PROGRESS_CHARS } from "./ui/toolOutput"
import {
  formatAllowance,
  formatTokens,
  formatToolArguments,
  lineCount,
  loadPromptHistory,
  pickChatModel,
  sameProject,
  savePromptHistory,
} from "./util"

type ChildProgress = {
  id: string
  seq: number
  startSeq: number
  name: string
  description?: string
  status: "running" | "completed" | "error" | "cancelled"
  activity: string
  trace?: string
  text?: string
  textTruncated?: boolean
  error?: string
  events?: ActorEvent[]
}

export type BackgroundActor = {
  id: string
  startSeq: number
  name: string
  description?: string
  status: "running" | "completed" | "error" | "cancelled"
  activity: string
  trace?: string
  text?: string
  textTruncated?: boolean
  error?: string
  events?: ActorEvent[]
}

type BackgroundJobProgress = {
  id: string
  seq: number
  status: "running" | "completed" | "failed" | "killed" | "cancelled"
  lines: number
  exitCode: number | null
  outputTail?: string
  command?: string
  events?: ActorEvent[]
}

export type ToolView = {
  id: string
  name: string
  summary: string
  status: "running" | "ok" | "error" | "cancelled" | "skipped"
  output: string
  error: string | null
  durationMs: number | null
  startedAt?: number
  edited?: boolean
  children?: ChildProgress[]
  backgroundJob?: BackgroundJobProgress
}

export type DiffBlock = {
  path: string
  patch: string
}

export type PromptImage = MessageAttachment & { id: string; token?: string }

export type UiMessageBackground = {
  kind: string
  actorId?: string
  status?: string
  title?: string
}

export type UiMessage = {
  id: string
  role: "user" | "assistant" | "tool" | "system"
  content: string
  reasoning: string
  streaming: boolean
  createdAt: string
  toolCalls: ToolView[]
  diffs: DiffBlock[]
  reasoningOpen: boolean
  images?: PromptImage[]
  unapplied?: boolean
  background?: UiMessageBackground
}

export type TodoItem = {
  id: string
  content: string
  status: string
}

export type PermissionState = {
  sessionId?: string
  requestId: string
  toolCallId?: string
  tool: string
  kind: string
  preview: string
  choices: string[]
  shellCommand?: string
  subagent?: string
  childSessionId?: string
  taskCallId?: string
}

export type QuestionState = QuestionRequest & {
  sessionId: string
  options: NonNullable<QuestionRequest["options"]>
  subagent?: string
  childSessionId?: string
  taskCallId?: string
}

export type Effort = "minimal" | "low" | "medium" | "high" | "xhigh" | "max" | "off"

export type DialogState =
  | { type: "permission-preview"; preview: string }
  | { type: "todos" }
  | null
  | { type: "palette" }
  | { type: "effort" }
  | { type: "theme" }
  | { type: "restart"; version?: string }
  | { type: "update" }
  | { type: "models" }
  | { type: "sessions" }
  | { type: "tree" }
  | { type: "help" }
  | { type: "cost" }
  | { type: "timing" }
  | { type: "export"; format: ExportFormat }
  | { type: "pending" }
  | { type: "find"; query: string }
  | { type: "connect" }
  | { type: "doctor" }
  | { type: "checkpoints" }
  | { type: "changes"; scope: "turn" | "workspace"; checkpointId?: string }
  | { type: "skills" }
  | { type: "skill"; name: string }
  | { type: "learned" }
  | { type: "memory" }
  | { type: "rewind"; checkpoint?: Checkpoint; steps?: number; label?: "undo" | "rewind" }
  | { type: "turns" }
  | { type: "history" }
  | { type: "mcp" }
  | { type: "agents" }
  | { type: "tasks" }
  | { type: "buddy"; question?: string }
  | { type: "context" }
  | { type: "summary" }
  | { type: "actor-transcript"; sessionId: string; title?: string; status?: string }

export type ToastTone = "info" | "success" | "warning" | "error"

export type Toast = {
  id: number
  text: string
  tone: ToastTone
}

/** A terminal run warning that stays in the transcript after toasts expire. */
export type RunNotice = {
  id: number
  tone: "warning" | "error"
  title: string
  text: string
}

/** A provider retry that is currently waiting before the next attempt. */
export type ProviderRetry = {
  attempt: number
  max: number
  delayMs: number
  model: string
  code: string
}

/** A prompt accepted while another run is active, waiting in the server FIFO. */
export type QueuedPrompt = {
  id: string
  text: string
  attachmentCount?: number
  blockedReason?: string
}

type Connection = "offline" | "connecting" | "online" | "reconnecting"
type ContextState = {
  window: number | null
  tokens: number | null
  percent: number | null
  estimated?: boolean
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))
const NO_ARG = Symbol("no-arg")
const HISTORY_LIMIT = 200

type CallableSignal<T> = {
  (): T
  (value: T | ((previous: T) => T)): T
}

function callableSignal<T>(initial: T): CallableSignal<T> {
  const [get, set] = createSignal(initial)
  const apply = set as unknown as (value: T | ((previous: T) => T)) => T
  return ((value: T | ((previous: T) => T) | typeof NO_ARG = NO_ARG) => {
    if (value === NO_ARG) return get()
    return apply(value)
  }) as CallableSignal<T>
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {}
}

function text(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback
}

function number(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback
}

function backgroundFromDisplay(display: BackgroundResultDisplay): UiMessageBackground {
  return {
    kind: display.kind,
    ...(display.actorId ? { actorId: display.actorId } : {}),
    status: display.status,
    title: display.title,
  }
}

function liveBackground(
  data: Record<string, unknown>,
  parsed: BackgroundResultDisplay | null,
): UiMessageBackground | undefined {
  const kind = sanitizeTerminalText(text(data.kind) || parsed?.kind || "").trim()
  const actorId = sanitizeTerminalText(text(data.actor_id) || parsed?.actorId || "").trim()
  const status = sanitizeTerminalText(text(data.status) || parsed?.status || "").trim()
  const title = sanitizeTerminalText(text(data.title) || parsed?.title || "").trim()
  if (!kind && !actorId && !status && !title) return undefined
  return {
    kind: kind || "background",
    ...(actorId ? { actorId } : {}),
    ...(status ? { status } : {}),
    ...(title ? { title } : {}),
  }
}

const MAX_BACKGROUND_ACTOR_RESULT = ACTOR_REPORT_LIMIT
const MAX_BACKGROUND_ACTOR_ERROR = 1_000
const MAX_BACKGROUND_JOB_COMMAND = 500
const MAX_COMPLETED_BACKGROUND_ACTORS = 4
const MAX_INSPECTOR_TASKS = 200
const TASK_STATUS_VALUES: readonly TaskView["status"][] = [
  "pending",
  "running",
  "completed",
  "failed",
  "cancelled",
]
const TERMINAL_TASK_STATUSES: ReadonlySet<string> = new Set(["completed", "failed", "cancelled"])

function taskStatusValue(value: unknown): TaskView["status"] | null {
  const clean = text(value)
  return (TASK_STATUS_VALUES as readonly string[]).includes(clean)
    ? (clean as TaskView["status"])
    : null
}

function boundedTaskText(value: unknown, limit: number, fallback = ""): string {
  const raw = text(value, fallback)
  return sanitizeTerminalText(raw).slice(0, limit)
}

function optionalTaskText(value: unknown, limit: number): string | null {
  if (value === null || value === undefined) return null
  if (typeof value !== "string") return null
  const clean = sanitizeTerminalText(value).slice(0, limit)
  return clean ? clean : null
}

function taskFromEvent(
  current: TaskView | undefined,
  data: Record<string, unknown>,
): TaskView | null {
  const id = text(data.id)
  const status = taskStatusValue(data.status)
  if (!id || !status) return null
  const base: TaskView = current ?? {
    id,
    type: text(data.type, "agent"),
    parent_session_id: text(data.parent_session_id),
    child_session_id: null,
    originating_tool_call_id: null,
    title: boundedTaskText(data.title, 200, "task") || "task",
    description: "",
    status: "pending",
    progress_message: null,
    created_at: text(data.created_at, new Date().toISOString()),
    started_at: null,
    updated_at: text(data.updated_at, new Date().toISOString()),
    completed_at: null,
    output_reference: {},
    output_preview: null,
    error: null,
    cancel_supported: false,
    metadata: {},
  }
  const reference =
    data.output_reference &&
    typeof data.output_reference === "object" &&
    !Array.isArray(data.output_reference)
      ? (data.output_reference as TaskView["output_reference"])
      : (base.output_reference ?? {})
  const metadata =
    data.metadata && typeof data.metadata === "object" && !Array.isArray(data.metadata)
      ? (data.metadata as TaskView["metadata"])
      : (base.metadata ?? {})
  return {
    ...base,
    type: text(data.type) || base.type,
    parent_session_id: text(data.parent_session_id) || base.parent_session_id,
    child_session_id:
      "child_session_id" in data
        ? typeof data.child_session_id === "string"
          ? data.child_session_id
          : null
        : (base.child_session_id ?? null),
    originating_tool_call_id:
      "originating_tool_call_id" in data
        ? typeof data.originating_tool_call_id === "string"
          ? data.originating_tool_call_id
          : null
        : (base.originating_tool_call_id ?? null),
    title:
      "title" in data ? boundedTaskText(data.title, 200, base.title) || base.title : base.title,
    status,
    progress_message:
      "progress_message" in data
        ? optionalTaskText(data.progress_message, 500)
        : (base.progress_message ?? null),
    created_at: text(data.created_at) || base.created_at,
    started_at:
      "started_at" in data ? optionalTaskText(data.started_at, 64) : (base.started_at ?? null),
    updated_at: text(data.updated_at) || base.updated_at,
    completed_at:
      "completed_at" in data
        ? optionalTaskText(data.completed_at, 64)
        : (base.completed_at ?? null),
    output_reference: reference,
    output_preview:
      "output_preview" in data
        ? optionalTaskText(data.output_preview, 4_000)
        : (base.output_preview ?? null),
    error: "error" in data ? optionalTaskText(data.error, 1_000) : (base.error ?? null),
    cancel_supported:
      "cancel_supported" in data ? data.cancel_supported === true : Boolean(base.cancel_supported),
    metadata,
  }
}

function boundedBackgroundActorText(value: unknown, maxChars: number): string | undefined {
  const clean = sanitizeTerminalText(text(value)).trim()
  return clean ? clean.slice(0, maxChars) : undefined
}

function actorResultFields(
  rawText: unknown,
  rawTruncated: unknown,
  existing?: { text?: string; textTruncated?: boolean },
): { text?: string; textTruncated?: boolean } {
  const resultText = boundedBackgroundActorText(rawText, MAX_BACKGROUND_ACTOR_RESULT)
  if (resultText) {
    const overLimit = typeof rawText === "string" && rawText.length > MAX_BACKGROUND_ACTOR_RESULT
    return { text: resultText, textTruncated: rawTruncated === true || overLimit }
  }
  if (existing?.text) {
    return {
      text: existing.text,
      ...(existing.textTruncated !== undefined ? { textTruncated: existing.textTruncated } : {}),
    }
  }
  return {}
}

function trimCompletedBackgroundActors(actors: BackgroundActor[]): BackgroundActor[] {
  const completed = actors.filter((actor) => actor.status !== "running")
  if (completed.length <= MAX_COMPLETED_BACKGROUND_ACTORS) return actors
  const keep = new Set(completed.slice(-MAX_COMPLETED_BACKGROUND_ACTORS).map((actor) => actor.id))
  return actors.filter((actor) => actor.status === "running" || keep.has(actor.id))
}

function runEndTitle(reason: string): string {
  switch (reason) {
    case "error":
      return "Run failed"
    case "stalled":
      return "Run stalled"
    case "max_steps":
      return "Step limit reached"
    case "allowance_exceeded":
      return "Allowance limit reached"
    case "task_budget_exceeded":
      return "Task spending cap reached"
    default:
      return "Run ended early"
  }
}

function runEndFallback(reason: string): string {
  switch (reason) {
    case "stalled":
      return "No tool call succeeded for several steps, so the run stopped before finishing."
    case "max_steps":
      return "The step limit was reached before the run finished."
    case "allowance_exceeded":
      return "The provider allowance limit was reached before the run finished."
    case "task_budget_exceeded":
      return "Provider-reported spending reached the configured cap for this task."
    default:
      return `The run ended without a final answer (${reason}).`
  }
}

export class TuiStore {
  readonly session = callableSignal<Session | null>(null)
  readonly messages = callableSignal<UiMessage[]>([])
  readonly sessions = callableSignal<Session[]>([])
  readonly running = callableSignal(false)
  readonly cancelling = callableSignal(false)
  readonly connection = callableSignal<Connection>("offline")
  readonly usage = callableSignal<Usage | null>(null)
  readonly contextState = callableSignal<ContextState>({
    window: null,
    tokens: null,
    percent: null,
  })
  readonly todos = callableSignal<TodoItem[]>([])
  readonly permission = callableSignal<PermissionState | null>(null)
  readonly permissionQueue = callableSignal<PermissionState[]>([])
  readonly question = callableSignal<QuestionState | null>(null)
  readonly backgroundActors = callableSignal<BackgroundActor[]>([])
  readonly questionSubmitting = callableSignal(false)
  readonly permissionSubmitting = callableSignal(false)
  readonly dialog = callableSignal<DialogState>(null)
  readonly toasts = callableSignal<Toast[]>([])
  readonly runNotice = callableSignal<RunNotice | null>(null)
  readonly providerRetry = callableSignal<ProviderRetry | null>(null)
  readonly activeRunId = callableSignal<string | null>(null)
  readonly queuedPrompts = callableSignal<QueuedPrompt[]>([])
  private queueEventSeq = -1
  readonly models = callableSignal<ModelCatalog | null>(null)
  readonly modelsLoading = callableSignal(false)
  readonly meta = callableSignal<Meta | null>(null)
  readonly updateStatus = callableSignal<UpdateStatus | null>(null)
  readonly auth = callableSignal<AuthStatus | null>(null)
  readonly customCommands = callableSignal<
    Array<{ name: string; description: string; body: string }>
  >([])
  readonly expandedTools = callableSignal<string[]>([])
  readonly focusMessage = callableSignal<string | null>(null)
  readonly scrollTick = callableSignal(0)
  readonly theme = callableSignal<Theme>(resolveTheme(process.env.SIWAH_THEME))
  readonly runtimeError = callableSignal<string | null>(null)
  readonly files = callableSignal<string[]>([])
  readonly promptText = callableSignal("")
  readonly draftTarget = callableSignal({ id: "", carry: false })
  readonly runPhase = callableSignal<{ label: string; since: number } | null>(null)
  private readonly drafts = new Map<string, string>()
  private readonly progressSanitizers = new Map<string, TerminalStreamSanitizer>()

  private selectDraft(id: string, carry = false): void {
    const previous = this.draftTarget().id
    if (previous === id) return
    if (!carry) {
      this.drafts.set(previous, this.promptText())
      this.promptText(this.drafts.get(id) ?? "")
    } else {
      this.drafts.delete(previous)
    }
    this.draftTarget({ id, carry })
  }

  private setRunPhase(label: string | null): void {
    if (this.runPhase()?.label === label) return
    this.runPhase(label ? { label, since: Date.now() } : null)
  }
  readonly promptHeight = callableSignal(1)
  readonly history = callableSignal<string[]>([])
  readonly checkpoints = callableSignal<Checkpoint[]>([])
  readonly plan = callableSignal<PlanView | null>(null)
  readonly pendingMode = callableSignal<"build" | "plan">("build")
  readonly pendingModel = callableSignal<string | null>(null)
  readonly permissionMode = callableSignal<"ask" | "auto-edit" | "yolo">("ask")
  readonly pendingEffort = callableSignal<Effort | null>(null)
  readonly showReasoning = callableSignal(true)
  readonly hiddenSessions = callableSignal<string[]>([])
  readonly todosHidden = callableSignal(false)
  readonly mcpServers = callableSignal<McpServerStatus[]>([])
  readonly mcpLoading = callableSignal(false)
  readonly mcpError = callableSignal<string | null>(null)
  readonly teamBoard = callableSignal<TeamBoard | null>(null)
  readonly teamLoading = callableSignal(false)
  readonly teamError = callableSignal<string | null>(null)
  readonly tasks = callableSignal<TaskView[]>([])
  readonly tasksLoading = callableSignal(false)
  readonly tasksError = callableSignal<string | null>(null)
  readonly buddyTurns = callableSignal<BuddyTurn[]>([])
  readonly buddySubmitting = callableSignal(false)
  readonly buddyError = callableSignal<BuddyErrorInfo | null>(null)
  readonly contextBreakdown = callableSignal<ContextBreakdown | null>(null)
  readonly contextLoading = callableSignal(false)
  readonly contextError = callableSignal<string | null>(null)
  readonly branchSummary = callableSignal<BranchSummary | null>(null)
  readonly branchSummaryLoading = callableSignal(false)
  readonly branchSummaryError = callableSignal<string | null>(null)
  readonly learningError = callableSignal<string | null>(null)
  readonly skillError = callableSignal<string | null>(null)
  readonly memoryError = callableSignal<string | null>(null)
  readonly skillsError = callableSignal<string | null>(null)
  private modelLoad: Promise<void> | null = null
  private modelReady: Promise<void> | null = null
  private startupAuth: Promise<void> | null = null
  private mcpLoad: Promise<void> | null = null
  private mcpRefreshedAt = Number.NEGATIVE_INFINITY
  private readonly mcpRestarts = new Set<string>()
  private readonly promptHistory: string[] = []
  private historyIndex = 0
  private api: SiwahApi | null = null
  private streamAbort: AbortController | null = null
  private lastSeq = 0
  private toastId = 0
  private readonly toastTimers = new Map<number, ReturnType<typeof setTimeout>>()
  private sessionListRevision = 0
  private sessionListAppliedRevision = 0
  private runNoticeId = 0
  private pendingRunError: { code: string; message: string } | null = null
  private filesSession: string | null = null
  private filesLoadedAt = 0
  private sessionEpoch = 0
  private sessionLoading = false
  private submitting = false
  private pendingAdmission: {
    sessionId: string
    response: ReturnType<SiwahApi["sendMessage"]>
  } | null = null
  private cancellation: symbol | null = null
  private readonly requestVersions = new Map<string, number>()
  private readonly seenEventIds = new Set<string>()
  private readonly decidingPermissions = new WeakSet<PermissionState>()
  private permissionDecision: PermissionState | null = null
  private questionRevision = 0
  private updateNotified = ""
  private streamBuffers = new Map<string, { content: string; reasoning: string }>()
  private streamTimer: ReturnType<typeof setTimeout> | null = null
  private readonly buddyNotifier = new BuddyNotifier()

  activeMessage = () =>
    [...this.messages()].reverse().find((message) => message.role === "assistant") ?? null
  currentModel = () =>
    this.session()?.model ?? this.pendingModel() ?? this.models()?.roles?.main ?? "not configured"
  usingChatGPTPlan = () => {
    const provider = this.currentModel().split("/", 1)[0]
    return (
      this.auth()?.providers?.some(
        (item) => item.provider === provider && item.browser_method === "chatgpt" && item.file_set,
      ) ?? false
    )
  }
  currentModelInfo = () => {
    const model = this.currentModel()
    for (const provider of this.models()?.providers ?? []) {
      for (const item of provider.models ?? []) {
        if (`${provider.provider}/${item.id}` === model) return item
      }
    }
    return null
  }
  projectSessions = () => {
    const cwd = this.workspacePath()
    return this.sessions().filter((session) => sameProject(session.cwd, cwd))
  }
  visibleProjectSessions = () => {
    const hidden = new Set(this.hiddenSessions())
    const active = this.session()
    const sessions = this.projectSessions().filter((session) => !hidden.has(session.id))
    if (active && !hidden.has(active.id) && !sessions.some((item) => item.id === active.id)) {
      return [active, ...sessions]
    }
    return sessions
  }
  sessionRunning = (session: Session) =>
    session.id === this.session()?.id ? this.running() : session.status === "running"
  otherSessions = () => {
    const cwd = this.workspacePath()
    return this.sessions().filter((session) => !sameProject(session.cwd, cwd))
  }
  /** Structured active-context reading for the TUI; never cumulative session usage. */
  contextReading() {
    const context = this.contextState()
    const usage = this.usage()
    const info = this.currentModelInfo()
    const live = context.estimated !== undefined
    const window = live
      ? context.window
      : (context.window ?? info?.context_window ?? usage?.context_window ?? null)
    const tokens = live ? context.tokens : (context.tokens ?? usage?.context_tokens ?? null)
    const percent =
      window === null
        ? null
        : (context.percent ??
          (live ? null : usage?.context_percent) ??
          (tokens !== null ? Math.min(100, (tokens / window) * 100) : null))
    return { tokens, window, percent, estimated: context.estimated }
  }
  contextSummary = (): string => {
    const { tokens, window, percent, estimated } = this.contextReading()
    const marker = estimated && tokens !== null ? "~" : ""
    if (!window) return tokens === null ? "ctx —" : `ctx ${marker}${formatTokens(tokens)}`
    const size =
      tokens !== null
        ? `${marker}${formatTokens(tokens)}/${formatTokens(window)}`
        : formatTokens(window)
    const share = percent !== null ? ` ${contextPercentLabel(percent)}` : ""
    const compact = percent !== null && percent >= 95 ? " · compact" : ""
    return `ctx ${size}${share}${compact}`
  }
  contextTone = (): ThemeColor => {
    const percent = this.contextReading().percent ?? 0
    if (percent >= 95) return this.theme().error
    if (percent >= 80) return this.theme().warning
    return this.theme().dim
  }
  usageSummary = (): string => {
    const usage = this.usage()
    const total = (usage?.input_tokens ?? 0) + (usage?.output_tokens ?? 0)
    const hasCost = (usage?.cost_steps ?? 0) > 0 || (usage?.cost ?? 0) > 0
    const hasAllowance = (usage?.allowance_steps ?? 0) > 0 || (usage?.allowance ?? 0) > 0
    const allowance = usage?.allowance ?? 0
    const cost = usage?.cost ?? 0
    const billing =
      hasAllowance && (allowance !== cost || !hasCost)
        ? `${formatAllowance(allowance)} allowance`
        : hasCost
          ? formatAllowance(cost)
          : "cost —"
    return `${formatTokens(total)} tok · ${billing}`
  }
  currentMode = () => (this.session()?.mode as "build" | "plan" | undefined) ?? this.pendingMode()
  effort = (): string | null => {
    const value = this.session()?.metadata?.effort
    if (typeof value === "string" && value.length > 0) return value === "off" ? null : value
    const pending = this.pendingEffort()
    return pending === "off" ? null : pending
  }
  effortOptions = (): Effort[] => {
    const info = this.currentModelInfo()
    const supported = (info?.efforts ?? []).filter((value) => value !== "none")
    if (supported.length > 0) return ["off", ...supported] as Effort[]
    return ["off"]
  }
  workspacePath = () => this.session()?.cwd ?? process.env.SIWAH_WORKSPACE ?? process.cwd()

  buddyStatus = () => buddyStatusFromMeta(this.meta())

  /** Async work may only publish into the session generation that started it. */
  private scope(): () => boolean {
    const epoch = this.sessionEpoch
    const sessionId = this.session()?.id
    return () => epoch === this.sessionEpoch && sessionId === this.session()?.id
  }

  private latestRequest(key: string): () => boolean {
    const current = this.scope()
    const version = (this.requestVersions.get(key) ?? 0) + 1
    this.requestVersions.set(key, version)
    return () => current() && this.requestVersions.get(key) === version
  }

  private beginSessionChange(resetExpanded = true): number {
    this.sessionEpoch += 1
    this.sessionLoading = true
    this.streamAbort?.abort()
    this.streamAbort = null
    if (this.streamTimer !== null) clearTimeout(this.streamTimer)
    this.streamTimer = null
    this.streamBuffers.clear()
    this.progressSanitizers.clear()
    this.lastSeq = 0
    this.seenEventIds.clear()
    this.session(null)
    this.running(false)
    this.clearCancellation()
    this.setRunPhase(null)
    this.resetPermission()
    this.setQuestion(null)
    this.dialog(null)
    this.messages([])
    this.todos([])
    this.usage(null)
    this.contextState({ window: null, tokens: null, percent: null })
    this.checkpoints([])
    this.plan(null)
    if (resetExpanded) this.expandedTools([])
    this.backgroundActors([])
    this.tasks([])
    this.tasksLoading(false)
    this.tasksError(null)
    this.buddyTurns([])
    this.buddySubmitting(false)
    this.buddyError(null)
    this.buddyNotifier.reset()
    this.focusMessage(null)
    this.runtimeError(null)
    this.runNotice(null)
    this.providerRetry(null)
    this.pendingRunError = null
    this.queuedPrompts([])
    this.queueEventSeq = -1
    this.activeRunId(null)
    this.promptHistory.length = 0
    this.historyIndex = 0
    this.history([])
    this.files([])
    this.filesSession = null
    this.filesLoadedAt = 0
    this.customCommands([])
    this.pendingMode("build")
    this.pendingModel(null)
    return this.sessionEpoch
  }

  isToolExpanded(id: string): boolean {
    return this.expandedTools().includes(id)
  }

  toggleTool(id: string): void {
    this.expandedTools((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    )
  }

  loadHistory(): void {
    const entries = loadPromptHistory(this.workspacePath())
    this.promptHistory.splice(0, this.promptHistory.length, ...entries)
    this.historyIndex = this.promptHistory.length
    this.history([...this.promptHistory])
  }

  private mergeHistory(prompts: string[]): void {
    const merged = [...this.promptHistory]
    for (const prompt of prompts) {
      if (prompt.trim().length === 0 || merged.includes(prompt)) continue
      merged.push(prompt)
    }
    this.promptHistory.splice(0, this.promptHistory.length, ...merged.slice(-HISTORY_LIMIT))
    this.historyIndex = this.promptHistory.length
    this.history([...this.promptHistory])
    savePromptHistory(this.workspacePath(), this.promptHistory)
  }

  async hydrateHistoryFromProject(): Promise<void> {
    if (!this.api || this.history().length > 0) return
    const latest = [...this.projectSessions()].sort((left, right) =>
      right.updated_at.localeCompare(left.updated_at),
    )[0]
    if (!latest) return
    const current = this.scope()
    try {
      const messages = await this.api.messages(latest.id)
      if (!current()) return
      this.mergeHistory(
        messages.messages
          .filter((message) => message.role === "user" && message.delivery !== "unapplied")
          .map((message) => message.content ?? ""),
      )
    } catch {
      // Prompt history is best-effort.
    }
  }

  private async refreshRuntimeConfig(): Promise<RuntimeConfig | null> {
    if (process.env.SIWAH_SERVER && process.env.SIWAH_LAUNCHER !== "1") return null
    try {
      const runtime = await resolveRuntimeFromFile()
      const candidate = new SiwahApi(runtime)
      await candidate.health()
      this.connection("online")
      this.runtimeError(null)
      return runtime
    } catch {
      return null
    }
  }

  async initialize(): Promise<void> {
    try {
      const runtime = await resolveRuntime()
      this.api = new SiwahApi(runtime, () => this.refreshRuntimeConfig())
      let meta: Meta
      try {
        ;[meta] = await Promise.all([this.api.meta(), this.api.health()])
      } catch (error) {
        if (!(await this.api.refreshRuntime())) throw error
        ;[meta] = await Promise.all([this.api.meta(), this.api.health()])
      }
      if (meta.protocol !== SUPPORTED_PROTOCOL) {
        throw new Error(
          `Unsupported daemon protocol ${meta.protocol}; this TUI requires ${SUPPORTED_PROTOCOL}. Restart matching daemon and TUI versions.`,
        )
      }
      this.meta(meta)
      this.pendingEffort((meta.default_effort as Effort | null | undefined) ?? null)
      this.connection("online")
      // A launch is the moment the user expects to hear about a new release;
      // do not let a stale on-disk cache hide a version published today.
      void this.checkForUpdate(true)
      const auth = this.reloadAuth()
      this.startupAuth = auth
      void this.reloadModels()
      void auth.then(() => {
        this.startupAuth = null
      })
      void this.reloadCommands()
      await Promise.all([this.reloadSessions(), auth, this.reloadPermissionMode()])
      const requested = process.env.SIWAH_PERMISSION_MODE
      if (requested === "ask" || requested === "auto-edit" || requested === "yolo") {
        try {
          const result = await this.api.setPermissionMode(requested)
          this.permissionMode(result.mode as "ask" | "auto-edit" | "yolo")
        } catch {
          // Keep the daemon's current mode if the older daemon rejects the request.
        }
      }
      this.loadHistory()
      void this.hydrateHistoryFromProject()
      const sessionId = process.env.SIWAH_SESSION
      if (sessionId) {
        await this.openSession(sessionId)
      } else {
        const providers = this.auth()?.providers ?? []
        const ready = providers.some(
          (provider) => !provider.env || provider.env_set || provider.file_set,
        )
        const needsKey = providers.some(
          (provider) => Boolean(provider.env) && !provider.env_set && !provider.file_set,
        )
        if (
          !this.dialog() &&
          !this.session() &&
          this.sessions().length === 0 &&
          !ready &&
          needsKey
        ) {
          this.dialog({ type: "connect" })
        }
      }
    } catch (error) {
      this.api = null
      this.runtimeError(errorSuggestion(error))
      this.connection("offline")
    }
  }

  async reloadSessions(options: { quiet?: boolean } = {}): Promise<void> {
    if (!this.api) return
    const api = this.api
    const revision = ++this.sessionListRevision
    try {
      const result = await api.sessions()
      if (api === this.api && revision > this.sessionListAppliedRevision) {
        this.sessionListAppliedRevision = revision
        this.sessions(
          result.sessions.filter(
            (session) => !session.metadata?.parent_session_id && !session.metadata?.subagent,
          ),
        )
      }
    } catch (error) {
      if (!options.quiet) this.notify(errorSuggestion(error), "error")
    }
  }

  async reloadPermissionMode(): Promise<void> {
    if (!this.api) return
    try {
      const result = await this.api.permissionMode()
      const mode = result.mode
      if (mode === "ask" || mode === "auto-edit" || mode === "yolo") this.permissionMode(mode)
    } catch {
      // Older daemon: keep the local default.
    }
  }

  toggleReasoningVisibility(): void {
    const next = !this.showReasoning()
    this.showReasoning(next)
    this.notify(next ? "Reasoning shown" : "Reasoning hidden", "info")
  }

  async setPermissionMode(mode: "ask" | "auto-edit" | "yolo"): Promise<void> {
    if (!this.api) {
      this.permissionMode(mode)
      return
    }
    try {
      const result = await this.api.setPermissionMode(mode)
      this.permissionMode(result.mode as "ask" | "auto-edit" | "yolo")
      this.notify(
        mode === "yolo" ? "Auto bypass enabled: tools run without prompts" : `Permissions: ${mode}`,
        mode === "yolo" ? "warning" : "info",
      )
    } catch (error) {
      this.notify(errorSuggestion(error), "error")
    }
  }

  async setEffort(effort: Effort): Promise<void> {
    const active = this.session()
    const current = this.latestRequest("effort")
    this.pendingEffort(effort)
    if (!this.api) {
      this.notify(
        effort === "off" ? "Effort: provider default" : `Effort: ${effort} (next session)`,
        "info",
      )
      return
    }
    try {
      await this.api.setDefaultEffort(effort)
      if (active) {
        const updated = await this.api.updateSession(active.id, { effort })
        if (!current()) return
        this.session((session) =>
          session
            ? {
                ...session,
                metadata: { ...session.metadata, effort: updated.metadata?.effort ?? effort },
              }
            : session,
        )
      }
      if (!current()) return
      this.notify(effort === "off" ? "Effort: provider default" : `Effort: ${effort}`, "info")
    } catch (error) {
      if (!current()) return
      this.notify(errorSuggestion(error), "error")
    }
  }

  reloadModels(replace = false): Promise<void> {
    const api = this.api
    if (!api) return Promise.resolve()
    if (this.modelLoad && !replace) return this.modelLoad
    const { promise: ready, resolve } = Promise.withResolvers<void>()
    this.modelReady = ready
    this.modelsLoading(true)
    const load: Promise<void> = Promise.resolve()
      .then(() => this.loadModelCatalog(api, () => this.modelLoad === load, resolve))
      .finally(() => {
        resolve()
        if (this.modelLoad === load) {
          this.modelLoad = null
          this.modelReady = null
          this.modelsLoading(false)
        }
      })
    this.modelLoad = load
    return load
  }

  private async loadModelCatalog(
    api: SiwahApi,
    current: () => boolean,
    ready: () => void,
  ): Promise<void> {
    type Provider = NonNullable<ModelCatalog["providers"]>[number]
    if (this.startupAuth) {
      await this.startupAuth
    }
    if (!current()) return
    const names = this.auth()?.providers?.map((item) => item.provider) ?? []
    const publish = (catalog: ModelCatalog, defaults: Provider[]) => {
      this.models(catalog)
      if (!this.session() && !this.pendingModel() && !catalog.roles?.main) {
        for (const provider of defaults) {
          const first = pickChatModel(provider.provider, provider.models ?? [])
          if (first) {
            this.pendingModel(first)
            break
          }
        }
      }
      if (this.session()?.model || this.pendingModel() || catalog.roles?.main) ready()
    }
    if (!names.length) {
      try {
        const catalog = await api.models()
        if (current()) publish(catalog, catalog.providers ?? [])
      } catch (error) {
        if (current()) this.notify(errorSuggestion(error), "warning")
      }
      return
    }

    let roles = this.models()?.roles
    const previous = new Map(this.models()?.providers?.map((row) => [row.provider, row]))
    const rows = names.map((name) => previous.get(name))
    const finished = new Set<number>()
    await Promise.all(
      names.map(async (name, index) => {
        try {
          const catalog = await api.models(name)
          roles = catalog.roles
          rows[index] = catalog.providers?.find((item) => item.provider === name) ?? {
            provider: name,
          }
        } catch (error) {
          rows[index] ??= { provider: name, error: errorSuggestion(error) }
        }
        if (!current()) return
        finished.add(index)
        const pending = rows.findIndex((_, position) => !finished.has(position))
        const defaults = rows.slice(0, pending === -1 ? rows.length : pending)
        publish(
          { roles, providers: rows.filter((row) => row !== undefined) },
          defaults.filter((row) => row !== undefined),
        )
      }),
    )
  }

  async ensureProviders(): Promise<void> {
    if (!this.api) throw new Error("daemon unavailable")
    await this.api.ensureProviders()
    await this.reloadAuth()
    await this.reloadModels(true)
  }

  async login(provider: string, apiKey: string): Promise<void> {
    if (!this.api) throw new Error("daemon unavailable")
    await this.api.authLogin(provider, apiKey)
    await this.refreshConnectedProvider(provider)
  }

  async startBrowserLogin(provider: string, clientId?: string) {
    if (!this.api) throw new Error("daemon unavailable")
    return this.api.startBrowserLogin(provider, clientId)
  }

  async finishBrowserLogin(provider: string, flowId: string, code?: string): Promise<void> {
    if (!this.api) throw new Error("daemon unavailable")
    await this.api.finishBrowserLogin(provider, flowId, code)
    await this.refreshConnectedProvider(provider)
  }

  async chatGPTAccounts() {
    if (!this.api) throw new Error("daemon unavailable")
    const response = await this.api.chatGPTAccounts()
    return response.accounts
  }

  async chatGPTSignOut(clientId: string) {
    if (!this.api) throw new Error("daemon unavailable")
    const response = await this.api.chatGPTSignOut(clientId)
    await this.reloadAuth()
    await this.reloadModels(true)
    return response.revoked
  }

  private async refreshConnectedProvider(provider: string): Promise<void> {
    await this.reloadAuth()
    await this.reloadModels(true)
    const catalog = this.models()?.providers?.find((item) => item.provider === provider)
    if (catalog?.error) {
      this.notify(`Connected ${provider}; catalog unavailable: ${catalog.error}`, "warning")
      return
    }
    if (!this.session()) {
      const first = pickChatModel(provider, catalog?.models ?? [])
      if (first) this.pendingModel(first)
    }
  }

  async reloadAuth(): Promise<void> {
    if (!this.api) return
    try {
      this.auth(await this.api.authStatus())
    } catch {
      // Auth status is optional; the welcome screen still works.
    }
  }

  async checkForUpdate(refresh = false): Promise<void> {
    if (!this.api) return
    try {
      const status = await this.api.updateStatus(refresh)
      this.updateStatus(status)
      if (status.available && status.latest && this.updateNotified !== status.latest) {
        this.updateNotified = status.latest
        this.notify(`siwah ${status.latest} is available; run /update`, "info")
      }
    } catch {
      // Update checks are best effort: offline or unauthenticated remotes stay quiet.
    }
  }

  async applyUpdate(): Promise<void> {
    if (!this.api) {
      this.notify("Daemon unavailable", "error")
      return
    }
    this.openDialog({ type: "update" })
    try {
      const result = await this.api.applyUpdate()
      this.closeDialog()
      if (result.ok) {
        const version = result.to_version ?? this.meta()?.version ?? "latest"
        const status = this.updateStatus()
        if (status) {
          this.updateStatus({
            ...status,
            current: version,
            latest: version,
            available: false,
            can_apply: false,
            commits_behind: 0,
          })
        }
        if (result.restart_required) {
          this.openDialog({ type: "restart", version })
        } else {
          this.notify(result.detail || `siwah ${version} is up to date`, "success")
        }
      } else {
        this.notify(result.detail || "Update failed", "error")
      }
    } catch (error) {
      this.closeDialog()
      this.notify(errorSuggestion(error), "error")
    }
  }

  reloadMcp(): Promise<void> {
    if (this.mcpLoad) return this.mcpLoad
    this.mcpLoading(true)
    const load = this.loadMcpStatus().finally(() => {
      this.mcpLoad = null
      this.mcpLoading(false)
    })
    this.mcpLoad = load
    return load
  }

  private async loadMcpStatus(): Promise<void> {
    const api = this.api
    if (!api) return
    this.mcpError(null)
    try {
      const snapshot = (await api.mcpStatus(false)).servers ?? []
      this.mcpServers(snapshot)
      if (!snapshot.length) return
      if (
        snapshot.some((server) => server.status === "unprobed") ||
        performance.now() - this.mcpRefreshedAt >= 30_000
      ) {
        this.mcpServers((await api.mcpStatus(true)).servers ?? [])
        this.mcpRefreshedAt = performance.now()
      }
    } catch (error) {
      this.mcpError(errorSuggestion(error))
    }
  }

  async reloadBranchSummary(): Promise<void> {
    const api = this.api
    const session = this.session()
    if (!api || !session) {
      this.branchSummary(null)
      return
    }
    this.branchSummaryLoading(true)
    this.branchSummaryError(null)
    try {
      this.branchSummary(await api.branchSummary(session.id))
    } catch (error) {
      this.branchSummaryError(errorSuggestion(error))
    } finally {
      this.branchSummaryLoading(false)
    }
  }

  async reloadContext(): Promise<void> {
    const api = this.api
    const session = this.session()
    if (!api || !session) {
      this.contextBreakdown(null)
      return
    }
    this.contextLoading(true)
    this.contextError(null)
    try {
      this.contextBreakdown(await api.contextBreakdown(session.id))
    } catch (error) {
      this.contextError(errorSuggestion(error))
    } finally {
      this.contextLoading(false)
    }
  }

  async reloadTeam(): Promise<void> {
    const api = this.api
    const session = this.session()
    if (!api || !session) {
      this.teamBoard(null)
      return
    }
    this.teamLoading(true)
    this.teamError(null)
    try {
      this.teamBoard(await api.team(session.id))
    } catch (error) {
      this.teamError(errorSuggestion(error))
    } finally {
      this.teamLoading(false)
    }
  }

  async reloadTasks(): Promise<void> {
    const api = this.api
    const session = this.session()
    if (!api || !session) {
      this.tasks([])
      return
    }
    const current = this.scope()
    this.tasksLoading(true)
    this.tasksError(null)
    try {
      const response = await api.tasks(session.id, { includeTerminal: true, limit: 100 })
      if (!current()) return
      this.tasks((response.tasks ?? []).slice(0, MAX_INSPECTOR_TASKS))
    } catch (error) {
      if (current()) this.tasksError(errorSuggestion(error))
    } finally {
      if (current()) this.tasksLoading(false)
    }
  }

  async taskOutput(taskId: string, offset = 0, limit = 200_000): Promise<TaskOutput | null> {
    const api = this.api
    const session = this.session()
    if (!api || !session) return null
    try {
      return await api.taskOutput(session.id, taskId, offset, limit)
    } catch (error) {
      this.notify(errorSuggestion(error), "error")
      return null
    }
  }

  async cancelTask(taskId: string): Promise<TaskView | null> {
    const api = this.api
    const session = this.session()
    if (!api || !session) return null
    try {
      const updated = await api.cancelTask(session.id, taskId)
      if (session.id !== this.session()?.id) return null
      this.upsertTask(updated)
      const tone = updated.status === "cancelled" ? "info" : "warning"
      this.notify(`Task ${updated.id} · ${updated.status}`, tone)
      return updated
    } catch (error) {
      this.notify(errorSuggestion(error), "warning")
      if (session.id === this.session()?.id) void this.reloadTasks()
      return null
    }
  }

  private upsertTask(task: TaskView): void {
    this.tasks((items) => {
      const index = items.findIndex((item) => item.id === task.id)
      if (index < 0) return [task, ...items].slice(0, MAX_INSPECTOR_TASKS)
      const copy = items.slice()
      copy[index] = task
      return copy
    })
  }

  private applyTaskEvent(type: string, data: Record<string, unknown>): void {
    const id = text(data.id)
    if (!id) return
    const current = this.tasks().find((task) => task.id === id)
    if (current && TERMINAL_TASK_STATUSES.has(current.status)) return
    const next = taskFromEvent(current, data)
    if (!next) return
    if (current) {
      if (next.updated_at < current.updated_at) return
      if (
        next.updated_at === current.updated_at &&
        next.status === current.status &&
        next.progress_message === current.progress_message &&
        type !== "task.created"
      ) {
        return
      }
    }
    this.upsertTask(next)
  }

  async restartMcp(name: string): Promise<void> {
    if (!this.api || this.mcpRestarts.has(name)) return
    this.mcpRestarts.add(name)
    this.notify(`Reconnecting MCP server ${name}…`, "info")
    try {
      const server = await this.api.restartMcp(name)
      this.mcpServers((servers) => servers.map((item) => (item.name === name ? server : item)))
      if (server.status === "connected") {
        this.notify(
          `${name}: connected${server.tools?.length ? ` · ${server.tools.length} tools` : ""}`,
          "success",
        )
      } else {
        this.notify(
          `${name}: ${server.status}${server.error ? ` · ${server.error}` : ""}`,
          "warning",
        )
      }
    } catch (error) {
      this.notify(errorSuggestion(error), "error")
    } finally {
      this.mcpRestarts.delete(name)
    }
  }

  async reloadCommands(): Promise<void> {
    if (!this.api) return
    const current = this.latestRequest("commands")
    try {
      const response = await this.api.commands(this.workspacePath())
      if (!current()) return
      this.customCommands(response.commands ?? [])
    } catch {
      if (current()) this.customCommands([])
    }
  }

  async runCustomCommand(name: string, argumentsText: string): Promise<boolean> {
    const current = this.scope()
    const target = name.trim().replace(/^\//, "").toLowerCase()
    const find = () => this.customCommands().find((item) => item.name.toLowerCase() === target)
    let command = find()
    if (!command) {
      // The agent may have written commands/<name>.md during this session.
      // Reload once before rejecting the name.
      await this.reloadCommands()
      if (!current()) return false
      command = find()
    }
    if (!command) {
      this.notify(`Unknown command: /${target}`, "warning")
      return false
    }
    return this.sendPrompt(renderCommandBody(command.body, argumentsText))
  }

  async reloadCheckpoints(): Promise<void> {
    const active = this.session()
    const current = this.latestRequest("checkpoints")
    if (!this.api || !active) {
      this.checkpoints([])
      return
    }
    try {
      const response = await this.api.checkpoints(active.id)
      if (current()) this.checkpoints(response.checkpoints ?? [])
    } catch {
      if (current()) this.checkpoints([])
    }
  }

  async loadPlan(): Promise<void> {
    const active = this.session()
    const current = this.latestRequest("plan")
    if (!this.api || !active) {
      this.plan(null)
      return
    }
    try {
      const response = await this.api.plan(active.id)
      if (current()) this.plan(response)
    } catch {
      if (current()) this.plan(null)
    }
  }

  async createCheckpoint(label?: string): Promise<void> {
    const active = this.session()
    const current = this.scope()
    if (!this.api || !active) {
      this.notify("Start a session first", "warning")
      return
    }
    try {
      const checkpoint = await this.api.createCheckpoint(active.id, label)
      if (!current()) return
      await this.reloadCheckpoints()
      if (!current()) return
      this.notify(`Checkpoint saved: ${checkpoint.label ?? checkpoint.id}`, "success")
    } catch (error) {
      if (!current()) return
      this.notify(errorSuggestion(error), "error")
    }
  }

  async rewind(checkpointId?: string, steps = 1): Promise<void> {
    const active = this.session()
    const current = this.scope()
    if (!this.api || !active) {
      this.notify("Start a session first", "warning")
      return
    }
    try {
      const result = await this.api.rewind(active.id, {
        checkpoint_id: checkpointId,
        steps,
        confirm: true,
      })
      if (!current()) return
      await this.openSession(active.id)
      if (this.session()?.id === active.id)
        this.notify(`Rewound to ${result.checkpoint.label ?? result.checkpoint.id}`, "success")
    } catch (error) {
      if (current()) this.notify(errorSuggestion(error), "error")
    }
  }

  async compact(): Promise<void> {
    const active = this.session()
    const current = this.scope()
    if (!this.api || !active) {
      this.notify("Start a session first", "warning")
      return
    }
    try {
      const result = await this.api.compact(active.id)
      if (!current()) return
      await this.refreshUsage()
      if (!current()) return
      const saved = result.before_tokens - result.after_tokens
      const detail = saved > 0 ? `saved ${saved} tokens` : "already compact"
      this.notify(
        `Context compacted: ${result.before_tokens} -> ${result.after_tokens} tokens ` +
          `(${detail}); transcript unchanged`,
        "success",
      )
    } catch (error) {
      if (!current()) return
      this.notify(errorSuggestion(error), "error")
    }
  }

  async executePlan(): Promise<void> {
    const active = this.session()
    const current = this.scope()
    if (!this.api || !active) {
      this.notify("Start a session first", "warning")
      return
    }
    await this.loadPlan()
    if (!current()) return
    if (!this.plan()?.exists) {
      this.notify("No plan.md yet; run /plan first", "warning")
      return
    }
    await this.setMode("build")
    if (!current() || this.currentMode() !== "build") return
    await this.sendPrompt(
      "Read .siwah/plan.md and execute the plan step by step. Keep todos updated, " +
        "run the verifier after edits, and report any deviation before changing the plan.",
    )
  }

  async createSession(
    cwd = process.env.SIWAH_WORKSPACE ?? process.cwd(),
    model?: string,
    carryDraft = false,
  ): Promise<Session | null> {
    if (!this.api) return null
    const current = this.scope()
    while (
      this.modelReady &&
      !model &&
      !this.pendingModel() &&
      !this.session()?.model &&
      !this.models()?.roles?.main
    ) {
      const ready = this.modelReady
      await ready
      if (!current()) return null
      if (this.modelReady === ready) break
    }
    const selectedModel = model ?? this.pendingModel() ?? this.session()?.model ?? undefined
    const mode = this.pendingMode()
    const effort = this.pendingEffort()
    const epoch = this.beginSessionChange()
    try {
      const session = await this.api.createSession({
        cwd,
        model: selectedModel,
        mode,
      })
      if (epoch !== this.sessionEpoch) return null
      let active = session
      if (effort) {
        try {
          active = await this.api.updateSession(session.id, { effort })
        } catch (error) {
          if (epoch !== this.sessionEpoch) return null
          this.notify(errorSuggestion(error), "warning")
        }
      }
      if (epoch !== this.sessionEpoch) return null
      this.selectDraft(active.id, carryDraft)
      this.session(active)
      this.sessionLoading = false
      this.running(active.status === "running")
      this.pendingMode((active.mode as "build" | "plan") ?? "build")
      this.pendingModel(null)
      this.loadHistory()
      this.lastSeq = active.last_event_seq ?? 0
      this.startStream(session.id)
      void this.loadFiles()
      void this.reloadCommands()
      void this.refreshUsage()
      void this.reloadSessions()
      return active
    } catch (error) {
      if (epoch !== this.sessionEpoch) return null
      this.sessionLoading = false
      this.notify(errorSuggestion(error), "error")
      return null
    }
  }

  async loadActorTranscript(
    sessionId: string,
  ): Promise<{ session: Session; messages: UiMessage[]; running: boolean }> {
    if (!this.api) throw new Error("daemon unavailable")
    const [session, messageList] = await Promise.all([
      this.api.session(sessionId),
      this.api.messages(sessionId),
    ])
    const running = session.status === "running"
    return { session, messages: hydrateMessages(messageList.messages, running), running }
  }

  async switchSession(sessionId: string): Promise<void> {
    if (sessionId === this.session()?.id) return
    await this.openSession(sessionId)
  }

  async closeSessionTab(sessionId: string): Promise<void> {
    const active = this.session()
    const target =
      this.sessions().find((session) => session.id === sessionId) ??
      (active?.id === sessionId ? active : null)
    const running = sessionId === active?.id ? this.running() : target?.status === "running"
    if (running) {
      this.notify("Stop the run before closing this tab", "warning")
      return
    }
    this.hiddenSessions((current) =>
      current.includes(sessionId) ? current : [...current, sessionId],
    )
    if (active?.id !== sessionId) return
    const next = this.visibleProjectSessions().find((session) => session.id !== sessionId)
    if (next) {
      await this.openSession(next.id)
      return
    }
    this.beginSessionChange()
    this.selectDraft("")
    this.sessionLoading = false
    this.loadHistory()
    void this.loadFiles()
    void this.reloadCommands()
  }

  toggleTodos(): void {
    this.todosHidden((value) => !value)
  }

  async openSession(sessionId: string, options: { after?: number } = {}): Promise<void> {
    if (!this.api) return
    const sameSession = this.session()?.id === sessionId
    const epoch = this.beginSessionChange(!sameSession)
    try {
      const [session, messageList, usage] = await Promise.all([
        this.api.session(sessionId),
        this.api.messages(sessionId),
        this.api.usage(sessionId),
      ])
      if (epoch !== this.sessionEpoch) return
      const active = session
      this.hiddenSessions((current) => current.filter((item) => item !== sessionId))
      this.selectDraft(active.id, sameSession)
      this.session(active)
      const persistedError = record(active.metadata?.last_run_error)
      if (active.status === "error" && Object.keys(persistedError).length > 0) {
        const message = text(persistedError.message, "The run failed without an error message.")
        const code = text(persistedError.code)
        this.runNotice({
          id: ++this.runNoticeId,
          tone: "error",
          title: "Run failed",
          text: code && code !== "error" ? `${message} [${code}]` : message,
        })
      }
      this.sessionLoading = false
      this.running(active.status === "running")
      this.pendingMode((active.mode as "build" | "plan") ?? "build")
      this.pendingModel(null)
      this.activeRunId(
        active.status === "running" ? text(active.metadata?.active_run_id) || null : null,
      )
      const phase = active.metadata?.run_phase
      if (
        active.status === "running" &&
        phase &&
        typeof phase === "object" &&
        !Array.isArray(phase)
      ) {
        const label = "label" in phase ? text(phase.label) : ""
        const since = "since" in phase ? Date.parse(text(phase.since)) : NaN
        if (label && Number.isFinite(since)) this.runPhase({ label, since })
      }
      this.messages(hydrateMessages(messageList.messages, active.status === "running"))
      const toolActivity = active.metadata?.tool_activity
      if (Array.isArray(toolActivity)) {
        for (const item of toolActivity) {
          const activity = record(item)
          if (typeof activity.seq === "number") {
            this.applyToolActivity(text(activity.type), record(activity.data), activity.seq, {
              hydrated: true,
            })
          }
        }
      }
      if (active.prompt_queue) {
        this.applyQueue(active.prompt_queue.event_seq, active.prompt_queue.items)
      }
      this.scrollTick((value) => value + 1)
      this.usage(usage)
      this.contextState({
        window: usage.context_window ?? null,
        tokens: usage.context_tokens ?? null,
        percent: usage.context_percent ?? null,
      })
      this.todos(todosFromSession(session))
      this.checkpoints([])
      this.plan(null)
      this.loadHistory()
      this.mergeHistory(
        messageList.messages
          .filter((message) => message.role === "user" && message.delivery !== "unapplied")
          .map((message) => message.content ?? ""),
      )
      this.lastSeq = options.after ?? session.last_event_seq ?? 0
      const pendingQuestion =
        active.status === "running" ? this.hydrateQuestion(sessionId) : Promise.resolve()
      this.startStream(session.id)
      void this.loadFiles()
      void this.reloadCommands()
      await Promise.all([this.reloadCheckpoints(), this.loadPlan(), pendingQuestion])
    } catch (error) {
      if (epoch !== this.sessionEpoch) return
      this.sessionLoading = false
      this.notify(errorSuggestion(error), "error")
    }
  }

  async sendPrompt(
    input: string,
    options: { display?: string; images?: PromptImage[] } = {},
  ): Promise<boolean> {
    const prompt = input.trim()
    const images = options.images ?? []
    if ((!prompt && images.length === 0) || !this.api) return false
    if (this.submitting || this.sessionLoading) {
      this.notify("A prompt is already being submitted; wait a moment.", "warning")
      return false
    }
    if (this.cancelling() || this.permission() || this.question()) {
      this.notify("Resolve the current interaction before submitting.", "warning")
      return false
    }
    // Claim admission before any await (creation and cosmetic title updates included).
    this.submitting = true
    try {
      if (this.running()) {
        if (images.length > 0) {
          this.notify(
            "Images cannot redirect an active run. Wait for it to finish; draft kept.",
            "warning",
          )
          return false
        }
        const accepted = await this.steerPrompt(prompt)
        if (accepted) this.pushHistory(options.display ?? prompt)
        return accepted
      }
      if (!this.session()) {
        const created = await this.createSession(undefined, undefined, true)
        if (!created) return false
      }
      const session = this.session()
      if (!session) return false
      const current = this.scope()
      if (!session.title) {
        const title = prompt.split(/\r?\n/)[0]?.trim().slice(0, 80)
        if (title) {
          this.session({ ...session, title })
          this.setSessionTitle(session.id, title)
          try {
            const updated = await this.api.updateSession(session.id, { title })
            if (!current()) return false
            this.session((active) => (active ? { ...active, title: updated.title } : active))
          } catch {
            // A title is cosmetic; never block the prompt on it.
          }
        }
      }
      if (!current()) return false
      const localId = `local_${crypto.randomUUID()}`
      this.messages((messages) => [
        ...messages,
        {
          id: localId,
          role: "user",
          content: options.display ?? (prompt || "Image message"),
          reasoning: "",
          streaming: false,
          createdAt: new Date().toISOString(),
          toolCalls: [],
          diffs: [],
          reasoningOpen: false,
          images,
        },
      ])
      this.running(true)
      this.setSessionStatus(session.id, "running")
      this.runNotice(null)
      this.providerRetry(null)
      this.pendingRunError = null
      this.connection((connection) => (connection === "online" ? "online" : "connecting"))
      this.startStream(session.id)
      try {
        const admission = this.api.sendMessage(
          session.id,
          prompt,
          images.map(({ mime, data, name }) => ({ mime, data, name })),
        )
        this.pendingAdmission = { sessionId: session.id, response: admission }
        const response = await admission
        if (!current()) return false
        if (response.status === "steering") {
          // A different client started a run between our idle check and admission.
          // The steering event owns the user message; remove the optimistic echo.
          this.messages((messages) => messages.filter((message) => message.id !== localId))
          if (this.running() && !this.activeRunId()) this.activeRunId(response.run_id)
        } else if (response.status === "queued" && this.queueEventSeq >= 0) {
          this.messages((current) => current.filter((message) => message.id !== localId))
        } else if (response.status === "queued") {
          // The server owns the FIFO queue. Keep the local echo and show a
          // compact count in the activity line until the next run starts.
          this.queuedPrompts((current) => [
            ...current,
            { id: localId, text: options.display ?? (prompt || "Image message") },
          ])
        } else if (response.status === "running" && this.running() && !this.activeRunId()) {
          this.activeRunId(response.run_id)
        }
        if (prompt) this.pushHistory(options.display ?? prompt)
        return true
      } catch (error) {
        if (current()) {
          this.messages((messages) => messages.filter((message) => message.id !== localId))
          const conflict = error instanceof ApiError && error.code === "run_conflict"
          this.running(conflict)
          this.setSessionStatus(session.id, conflict ? "running" : "idle")
          this.notify(errorSuggestion(error), "error")
        }
        return false
      }
    } finally {
      this.pendingAdmission = null
      this.submitting = false
    }
  }

  async steerPrompt(input: string): Promise<boolean> {
    const session = this.session()
    const runId = this.activeRunId()
    const content = input.trim()
    if (!session || !this.api || !this.running() || !runId || !content) {
      this.notify("Active run is not ready for a correction. Retry; draft kept.", "warning")
      return false
    }
    const current = this.scope()
    try {
      await this.api.steer(session.id, runId, content)
      if (!current()) return false
      this.notify("Correction sent to the active task", "info")
      return true
    } catch (error) {
      if (current()) this.notify(errorSuggestion(error), "warning")
      return false
    }
  }

  async runShell(command: string, approved = false): Promise<void> {
    const session = this.session()
    if (!this.api || !session) return
    const current = this.scope()
    try {
      const result = await this.api.shell(session.id, command, approved)
      if (!current()) return
      if (!result.ok) {
        this.notify(result.output || "Command failed", "error")
      } else if (lineCount(result.output) > 20) {
        const id = `shell_${Date.now()}`
        this.messages((current) => [
          ...current,
          {
            id,
            role: "assistant",
            content: "",
            reasoning: "",
            streaming: false,
            createdAt: new Date().toISOString(),
            toolCalls: [
              {
                id: `${id}_call`,
                name: "bash",
                summary: `$ ${command}`,
                status: "ok",
                output: result.output,
                error: null,
                durationMs: null,
              },
            ],
            diffs: [],
            reasoningOpen: false,
          },
        ])
      } else {
        this.messages((current) => [
          ...current,
          {
            id: `shell_${Date.now()}`,
            role: "tool",
            content: `$ ${command}\n${result.output}`,
            reasoning: "",
            streaming: false,
            createdAt: new Date().toISOString(),
            toolCalls: [],
            diffs: [],
            reasoningOpen: false,
          },
        ])
      }
    } catch (error) {
      if (!current()) return
      if (error instanceof ApiError && error.code === "permission_required") {
        const details = record(error.details)
        this.enqueuePermission({
          sessionId: session.id,
          requestId: `shell_${Date.now()}`,
          tool: "bash",
          kind: "shell",
          preview: text(details.preview, `$ ${command}`),
          choices: ["once", "deny"],
          shellCommand: command,
        })
      } else {
        this.notify(errorSuggestion(error), "error")
      }
    }
  }

  private showPermission(next: PermissionState | null): void {
    this.permissionDecision = null
    this.permissionSubmitting(false)
    this.permission(next)
  }

  private enqueuePermission(next: PermissionState): void {
    const head = this.permission()
    if (head?.requestId === next.requestId) return
    const queued = this.permissionQueue()
    if (queued.some((item) => item.requestId === next.requestId)) return
    if (!head) {
      this.showPermission(next)
      return
    }
    this.permissionQueue([...queued, next])
  }

  private advancePermission(): void {
    const [next, ...rest] = this.permissionQueue()
    this.permissionQueue(rest)
    this.showPermission(next ?? null)
  }

  private removeQueuedPermission(requestId: string): void {
    const queued = this.permissionQueue()
    if (!queued.some((item) => item.requestId === requestId)) return
    this.permissionQueue(queued.filter((item) => item.requestId !== requestId))
  }

  private resetPermission(): void {
    this.permissionDecision = null
    this.permissionSubmitting(false)
    this.permissionQueue([])
    this.permission(null)
  }

  async resolvePermission(decision: PermissionChoice, reason?: string): Promise<void> {
    const permission = this.permission()
    const session = this.session()
    if (!permission || !session || !this.api) return
    if (permission.sessionId !== session.id || !permission.choices.includes(decision)) return
    if (this.decidingPermissions.has(permission)) return
    const current = this.scope()
    if (permission.shellCommand) {
      this.decidingPermissions.add(permission)
      try {
        this.advancePermission()
        if (decision !== "deny") await this.runShell(permission.shellCommand, true)
      } finally {
        this.decidingPermissions.delete(permission)
      }
      return
    }
    this.decidingPermissions.add(permission)
    this.permissionDecision = permission
    this.permissionSubmitting(true)
    try {
      await this.api.decidePermission(permission.sessionId, permission.requestId, decision, reason)
      if (current() && this.permission() === permission) this.advancePermission()
    } catch (error) {
      if (current()) this.notify(errorSuggestion(error), "error")
    } finally {
      this.decidingPermissions.delete(permission)
      if (this.permissionDecision === permission) {
        this.permissionDecision = null
        this.permissionSubmitting(false)
      }
    }
  }

  async abort(): Promise<void> {
    const api = this.api
    const session = this.session()
    if (!api || !session || !this.running() || this.cancellation) return
    const current = this.scope()
    const cancellation = Symbol("cancel run")
    this.cancellation = cancellation
    this.cancelling(true)
    const ownsCancellation = () => current() && this.cancellation === cancellation
    let reconciling = false
    try {
      // Esc can arrive after the local echo but before the daemon admits the run.
      const admission = this.pendingAdmission
      if (admission?.sessionId === session.id && !this.activeRunId()) {
        await admission.response.catch(() => undefined)
        if (!ownsCancellation() || !this.running()) return
      }
      const runId = this.activeRunId()
      const result = await api.abort(session.id)
      if (!ownsCancellation() || !this.running() || (runId && this.activeRunId() !== runId)) return
      this.clearQueuedPrompts()
      if (result.ok) {
        reconciling = true
        void this.reconcileCancellation(
          api,
          session.id,
          runId ?? this.activeRunId(),
          ownsCancellation,
        )
      } else {
        this.finishStoppedRun("idle")
        this.notify("No active run; session state cleared", "warning")
      }
    } catch (error) {
      if (ownsCancellation()) this.notify(`Could not cancel: ${errorSuggestion(error)}`, "error")
    } finally {
      if (!reconciling && ownsCancellation()) this.clearCancellation()
    }
  }

  private clearCancellation(): void {
    this.cancellation = null
    this.cancelling(false)
  }

  private finishStoppedRun(status: string): void {
    this.running(false)
    this.clearCancellation()
    this.activeRunId(null)
    this.setRunPhase(null)
    this.resetPermission()
    this.setQuestion(null)
    this.providerRetry(null)
    this.pendingRunError = null
    const active = this.session()
    if (active) {
      this.session({ ...active, status })
      this.setSessionStatus(active.id, status)
    }
    this.cancelRunningTools()
    this.finishStreaming()
  }

  private async reconcileCancellation(
    api: SiwahApi,
    sessionId: string,
    runId: string | null,
    ownsCancellation: () => boolean,
  ): Promise<void> {
    const ownsRun = () => ownsCancellation() && this.running() && this.activeRunId() === runId
    try {
      // Normally run.end arrives first. The daemon's live-task status is the
      // fallback when that event was lost or the stream is reconnecting.
      for (let attempt = 0; attempt < 4; attempt++) {
        await sleep(500)
        if (!ownsRun()) return
        try {
          const snapshot = await api.session(sessionId, AbortSignal.timeout(2000))
          if (!ownsRun()) return
          if (snapshot.status !== "running") {
            this.finishStoppedRun(snapshot.status)
            return
          }
        } catch {
          // A local network failure does not establish that the task stopped.
        }
      }
      if (ownsRun())
        this.notify("Run still active or unconfirmed. Press cancel to retry.", "warning")
    } finally {
      if (ownsCancellation()) this.clearCancellation()
    }
  }

  private setQuestion(question: QuestionState | null): void {
    this.questionRevision += 1
    if (this.question()?.request_id === question?.request_id) return
    this.questionSubmitting(false)
    this.question(question)
  }

  private pendingQuestionState(sessionId: string, question: QuestionRequest): QuestionState {
    const { subagent, session_id, task_call_id, ...base } = question
    const activeId = this.session()?.id
    const child = typeof session_id === "string" ? session_id : ""
    const childSessionId = child && child !== activeId ? child : undefined
    return {
      ...base,
      options: base.options ?? [],
      sessionId,
      ...(typeof subagent === "string" && subagent ? { subagent } : {}),
      ...(childSessionId ? { childSessionId } : {}),
      ...(typeof task_call_id === "string" && task_call_id ? { taskCallId: task_call_id } : {}),
    }
  }

  private async hydrateQuestion(sessionId: string): Promise<void> {
    if (!this.api) return
    const current = this.scope()
    const revision = this.questionRevision
    try {
      const question = await this.api.pendingQuestion(sessionId)
      if (current() && this.questionRevision === revision) {
        this.setQuestion(question ? this.pendingQuestionState(sessionId, question) : null)
      }
    } catch {
      // An older daemon can reject this endpoint; its event stream remains usable.
    }
  }

  async answerQuestion(answer: string | null): Promise<void> {
    const question = this.question()
    const session = this.session()
    if (!question || !session || !this.api || this.questionSubmitting()) return
    if (question.sessionId !== session.id) return
    const value = answer?.trim() ?? null
    const validChoice =
      value !== null &&
      value.length > 0 &&
      (question.allow_custom ||
        (question.multiple
          ? value
              .split("\n")
              .every((line) => question.options.some((option) => option.label === line))
          : question.options.some((option) => option.label === value)))
    if (value !== null && !validChoice) return
    const current = this.scope()
    this.questionSubmitting(true)
    try {
      await this.api.answerQuestion(session.id, question.request_id, value)
      if (current()) {
        const attribution = this.attributionFromState(question)
        if (attribution.childSessionId) {
          const label = this.questionTraceLabel(question.header, question.question)
          this.updateActorTrace(
            attribution.childSessionId,
            attribution.taskCallId,
            `[${value === null ? "dismissed" : "answered"}] question: ${label}`,
            "Working",
          )
        }
        if (this.question() === question) this.setQuestion(null)
      }
    } catch (error) {
      if (current() && this.question() === question) {
        if (error instanceof ApiError && error.status === 404) this.setQuestion(null)
        this.notify(errorSuggestion(error), "error")
      }
    } finally {
      if (current() && this.question() === question) this.questionSubmitting(false)
    }
  }

  private clearQueuedPrompts(): void {
    const ids = new Set(this.queuedPrompts().map((item) => item.id))
    if (ids.size > 0) {
      this.messages((current) => current.filter((message) => !ids.has(message.id)))
    }
    this.queuedPrompts([])
  }

  private applyQueue(seq: number, items: unknown): void {
    if (seq <= this.queueEventSeq || !Array.isArray(items)) return
    if (this.queueEventSeq === -1) this.clearQueuedPrompts()
    this.queueEventSeq = seq
    this.queuedPrompts(
      items.flatMap((entry) => {
        const item = record(entry)
        const id = text(item.id)
        if (!id) return []
        const blockedReason = text(item.blocked_reason)
        return [
          {
            id,
            text: text(item.preview),
            attachmentCount: number(item.attachment_count, 0),
            ...(blockedReason ? { blockedReason } : {}),
          },
        ]
      }),
    )
  }

  async removeQueuedPrompt(id: string) {
    const session = this.session()
    if (!session || !this.api) return null
    const current = this.scope()
    try {
      const item = await this.api.removeQueuedPrompt(session.id, id)
      if (!current()) return null
      this.queuedPrompts((items) => items.filter((entry) => entry.id !== id))
      return item
    } catch (error) {
      if (current()) this.notify(errorSuggestion(error), "warning")
      return null
    }
  }

  async resolveCorrection(id: string): Promise<boolean> {
    const session = this.session()
    if (!session || !this.api) return false
    const current = this.scope()
    try {
      await this.api.resolveCorrection(session.id, id)
      if (!current()) return false
      this.messages((items) => items.filter((message) => message.id !== id))
      return true
    } catch (error) {
      if (current()) this.notify(errorSuggestion(error), "warning")
      return false
    }
  }

  finishStreaming(): void {
    this.flushStreams()
    this.messages((current) =>
      current.map((message) => (message.streaming ? { ...message, streaming: false } : message)),
    )
  }

  /** Stop background work before the TUI exits so the terminal is restored. */
  shutdown(): void {
    this.streamAbort?.abort()
    this.streamAbort = null
    if (this.streamTimer !== null) {
      clearTimeout(this.streamTimer)
      this.streamTimer = null
    }
    this.streamBuffers.clear()
    this.progressSanitizers.clear()
    for (const timer of this.toastTimers.values()) clearTimeout(timer)
    this.toastTimers.clear()
  }

  private queueDelta(id: string, field: "content" | "reasoning", value: string): void {
    if (!id || !value) return
    // Fresh stream data means the retry wait is over; do not keep the
    // "retrying" activity line after the next attempt has started writing.
    this.providerRetry(null)
    const current = this.messages()
    const last = current[current.length - 1]
    if (last?.id !== id && !current.some((message) => message.id === id)) {
      this.updateMessage(id, (message) => ({ ...message, [field]: message[field] + value }))
      return
    }
    const buffer = this.streamBuffers.get(id) ?? { content: "", reasoning: "" }
    buffer[field] += value
    this.streamBuffers.set(id, buffer)
    if (this.streamTimer !== null) return
    this.streamTimer = setTimeout(() => {
      this.streamTimer = null
      this.flushStreams()
    }, 50)
  }

  private flushStreams(): void {
    if (this.streamTimer !== null) {
      clearTimeout(this.streamTimer)
      this.streamTimer = null
    }
    if (this.streamBuffers.size === 0) return
    const buffers = this.streamBuffers
    this.streamBuffers = new Map()
    this.messages((current) => {
      let next: UiMessage[] | null = null
      for (let index = 0; index < current.length; index += 1) {
        const message = current[index]
        const buffer = buffers.get(message.id)
        if (!buffer) continue
        if (!next) next = current.slice()
        next[index] = {
          ...message,
          content: message.content + buffer.content,
          reasoning: message.reasoning + buffer.reasoning,
        }
      }
      return next ?? current
    })
  }

  cancelRunningTools(options: { settleActors?: boolean } = {}): void {
    const settleActors = options.settleActors ?? true
    this.messages((current) =>
      current.map((message) => {
        const changes = message.toolCalls.some(
          (tool) =>
            tool.status === "running" ||
            (settleActors &&
              (tool.children?.some((child) => child.status === "running") ||
                tool.backgroundJob?.status === "running")),
        )
        if (!changes) return message
        return {
          ...message,
          toolCalls: message.toolCalls.map((tool) => {
            let next =
              tool.status === "running"
                ? { ...tool, status: "cancelled" as const, error: null }
                : tool
            if (settleActors) {
              const children = next.children?.map((child) =>
                child.status === "running"
                  ? {
                      ...child,
                      status: "cancelled" as const,
                      activity: "Cancelled",
                      ...(child.events
                        ? { events: settleActorEvents(child.events, "cancelled") }
                        : {}),
                    }
                  : child,
              )
              const backgroundJob =
                next.backgroundJob?.status === "running"
                  ? {
                      ...next.backgroundJob,
                      status: "cancelled" as const,
                      ...(next.backgroundJob.events
                        ? { events: settleActorEvents(next.backgroundJob.events, "cancelled") }
                        : {}),
                    }
                  : next.backgroundJob
              if (children !== next.children || backgroundJob !== next.backgroundJob) {
                next = { ...next, children, backgroundJob }
              }
            }
            return next
          }),
        }
      }),
    )
    if (settleActors) {
      this.backgroundActors((current) =>
        current.map((actor) =>
          actor.status === "running"
            ? {
                ...actor,
                status: "cancelled" as const,
                activity: "Cancelled",
                ...(actor.events ? { events: settleActorEvents(actor.events, "cancelled") } : {}),
              }
            : actor,
        ),
      )
    }
  }

  async selectModel(model: string): Promise<void> {
    const active = this.session()
    const current = this.latestRequest("model")
    if (!active) this.pendingModel(model)
    if (!this.api || !active) {
      const effort = this.effort()
      if (effort && !this.effortOptions().includes(effort as Effort)) {
        await this.setEffort("off")
        this.notify(`Effort reset: ${model} has no ${effort}`, "info")
      }
      this.notify(`Model: ${model} (next session)`, "success")
      return
    }
    try {
      const session = await this.api.updateSession(active.id, { model })
      if (!current()) return
      this.session((active) => (active ? { ...active, model: session.model } : active))
      this.pendingModel(null)
      this.contextState({ window: null, tokens: null, percent: null })
      this.usage((usage) =>
        usage
          ? { ...usage, context_window: null, context_tokens: null, context_percent: null }
          : usage,
      )
      void this.refreshUsage()
      const effort = this.effort()
      if (effort && !this.effortOptions().includes(effort as Effort)) {
        await this.setEffort("off")
        if (!current()) return
        this.notify(`Effort reset: ${model} has no ${effort}`, "info")
      }
      this.notify(`Model: ${model}`, "success")
    } catch (error) {
      if (!current()) return
      this.pendingModel(null)
      this.notify(errorSuggestion(error), "error")
    }
  }

  async setMode(mode: "build" | "plan"): Promise<void> {
    const active = this.session()
    const current = this.latestRequest("mode")
    if (!this.api || !active) {
      this.pendingMode(mode)
      this.notify(`Mode: ${mode} (next session)`, "info")
      return
    }
    try {
      const updated = await this.api.updateSession(active.id, { mode })
      if (!current()) return
      this.session((session) => (session ? { ...session, mode: updated.mode } : session))
      this.pendingMode((updated.mode as "build" | "plan") ?? "build")
      this.notify(`Mode: ${mode}`, "info")
    } catch (error) {
      if (!current()) return
      this.pendingMode((active.mode as "build" | "plan") ?? "build")
      this.notify(errorSuggestion(error), "error")
    }
  }

  async forkSession(): Promise<void> {
    const active = this.session()
    const current = this.scope()
    if (!this.api || !active) {
      this.notify("Start a session first", "warning")
      return
    }
    try {
      const result = await this.api.forkSession(active.id)
      if (!current()) return
      await this.reloadSessions()
      if (!current()) return
      await this.openSession(result.session.id)
      if (this.session()?.id === result.session.id) this.notify("Session forked", "success")
    } catch (error) {
      if (current()) this.notify(errorSuggestion(error), "error")
    }
  }

  async forkCheckpoint(checkpointId: string): Promise<void> {
    const active = this.session()
    const current = this.scope()
    if (!this.api || !active) {
      this.notify("Start a session first", "warning")
      return
    }
    try {
      const result = await this.api.forkSession(active.id, undefined, checkpointId)
      if (!current()) return
      await this.reloadSessions()
      if (!current()) return
      await this.openSession(result.session.id)
      if (this.session()?.id === result.session.id)
        this.notify("Session forked from checkpoint", "success")
    } catch (error) {
      if (current()) this.notify(errorSuggestion(error), "error")
    }
  }

  async refreshUsage(): Promise<void> {
    const active = this.session()
    if (!this.api || !active) return
    const current = this.latestRequest("usage")
    try {
      const response = await this.api.usage(active.id)
      if (current()) this.usage(response)
    } catch {
      // Status bar keeps the last known values.
    }
  }

  async loadFiles(force = false): Promise<void> {
    if (!this.api) return
    const active = this.session()
    const cwd = active?.cwd ?? process.env.SIWAH_WORKSPACE ?? process.cwd()
    const key = active?.id ?? cwd
    if (!force && this.filesSession === key && Date.now() - this.filesLoadedAt < 30_000) return
    const current = this.latestRequest("files")
    try {
      const result = active
        ? await this.api.files(active.id, 5000)
        : await this.api.filesForCwd(cwd, 5000)
      if (!current()) return
      const files = result.files ?? []
      const dirs = new Set<string>()
      for (const file of files) {
        const parts = file.split("/")
        for (let index = 1; index < parts.length; index += 1) {
          dirs.add(`${parts.slice(0, index).join("/")}/`)
        }
      }
      this.files([...dirs].sort().concat(files))
      this.filesSession = key
      this.filesLoadedAt = Date.now()
    } catch {
      if (current()) {
        this.files([])
        this.filesSession = null
      }
    }
  }

  toggleReasoning(messageId: string): void {
    this.messages((current) =>
      current.map((message) =>
        message.id === messageId ? { ...message, reasoningOpen: !message.reasoningOpen } : message,
      ),
    )
  }

  setTheme(name: ThemeName): void {
    this.theme(resolveTheme(name, undefined, this.workspacePath()))
    try {
      saveTheme(name)
    } catch {
      // A read-only config must not take down the TUI.
    }
  }

  async latestTiming() {
    const session = this.session()
    if (!session || !this.api) return null
    const current = this.scope()
    const timing = await this.api.timing(session.id)
    return current() ? timing : null
  }

  previewExport(format: ExportFormat) {
    const session = this.session()
    if (!this.api || !session) throw new Error("Open a session to export it")
    return this.api.exportSession(session.id, format)
  }

  async reviewChanges(
    scope: "turn" | "workspace" | "restore",
    checkpointId?: string,
    filePath?: string,
    end?: string,
  ) {
    const session = this.session()
    if (!this.api || !session) return null
    const current = this.scope()
    const response = await this.api.changes(session.id, scope, checkpointId, filePath, end)
    return current() ? response : null
  }

  async selectedUndo(
    action: "choices" | "preview" | "apply",
    base: string,
    end: string,
    path: string,
    hunk: number | null = null,
    token?: string,
  ) {
    const session = this.session()
    if (!this.api || !session) return null
    const current = this.scope()
    const response = await this.api.selectedUndo(session.id, {
      action,
      base,
      end,
      path,
      hunk,
      token,
    })
    if (!current()) return null
    if (action === "apply" && response.checkpoint_id) {
      void this.reloadCheckpoints()
      void this.loadFiles(true)
    }
    return response
  }

  async askBuddy(question: string, selectedContext?: string | null): Promise<boolean> {
    const status = this.buddyStatus()
    if (!status.enabled) {
      this.buddyError({
        code: "buddy_disabled",
        message: BUDDY_DISABLED_MESSAGE,
        retryable: false,
      })
      return false
    }
    const session = this.session()
    const api = this.api
    if (!session) {
      this.buddyError({
        code: "session_required",
        message: "Open a session before asking Buddy.",
        retryable: false,
      })
      return false
    }
    if (!api) {
      this.buddyError({
        code: "runtime_unavailable",
        message: "Daemon unavailable. Start `siwah serve` and retry.",
        retryable: false,
      })
      return false
    }
    if (this.buddySubmitting()) return false
    const request = buildBuddyRequest(question, {
      selectedContext,
      turns: this.buddyTurns(),
    })
    if (!request) {
      this.buddyError({
        code: "buddy_empty_question",
        message: "Ask Buddy a question.",
        retryable: false,
      })
      return false
    }
    const current = this.scope()
    this.buddySubmitting(true)
    this.buddyError(null)
    try {
      const response = await api.buddyChat(session.id, request)
      if (!current()) return false
      const reply = clipBuddyText(response.reply, BUDDY_REPLY_LIMIT)
      if (!reply) {
        this.buddyError({
          code: "buddy_unavailable",
          message: "Buddy did not return a text reply.",
          retryable: true,
        })
        return false
      }
      const turn: BuddyTurn = {
        question: request.message,
        reply,
        provider: clipBuddyText(response.provider, 80) || "provider",
        model: clipBuddyText(response.model, 120) || "model",
        readOnly: response.read_only !== false,
        handoffAvailable: response.handoff_available !== false,
      }
      this.buddyTurns((turns) => [...turns, turn].slice(-MAX_BUDDY_TURNS))
      return true
    } catch (error) {
      if (current()) this.buddyError(buddyErrorInfo(error))
      return false
    } finally {
      if (current()) this.buddySubmitting(false)
    }
  }

  openDialog(dialog: DialogState): void {
    if (dialog?.type === "buddy") this.buddyError(null)
    this.dialog(dialog)
  }

  closeDialog(): void {
    this.dialog(null)
  }

  notify(message: string, tone: ToastTone = "info"): void {
    const toast = { id: ++this.toastId, text: message, tone }
    const retained = this.toasts().slice(-3)
    const retainedIds = new Set(retained.map((item) => item.id))
    for (const [id, timer] of this.toastTimers) {
      if (!retainedIds.has(id)) {
        clearTimeout(timer)
        this.toastTimers.delete(id)
      }
    }
    const timer = setTimeout(() => this.dismissToast(toast.id), toastDuration(tone))
    this.toastTimers.set(toast.id, timer)
    this.toasts([...retained, toast])
  }

  dismissToast(id: number): void {
    const timer = this.toastTimers.get(id)
    if (timer !== undefined) clearTimeout(timer)
    this.toastTimers.delete(id)
    this.toasts((current) => current.filter((item) => item.id !== id))
  }

  clearToasts(): void {
    for (const timer of this.toastTimers.values()) clearTimeout(timer)
    this.toastTimers.clear()
    this.toasts([])
  }

  async quickNote(note: string): Promise<void> {
    if (!this.api) {
      this.notify("Daemon unavailable", "error")
      return
    }
    try {
      const result = await this.api.quickNote(note)
      this.notify(result.changed ? "Saved to memory inbox" : "Note already saved", "success")
    } catch (error) {
      this.notify(errorSuggestion(error), "error")
    }
  }

  async listSkills(): Promise<SkillList> {
    this.skillsError(null)
    if (!this.api) {
      this.skillsError("Daemon unavailable")
      return { skills: [] }
    }
    try {
      return await this.api.skills(this.workspacePath())
    } catch (error) {
      const message = errorSuggestion(error)
      this.skillsError(message)
      this.notify(message, "error")
      return { skills: [] }
    }
  }

  async skill(name: string): Promise<SkillContent | null> {
    this.skillError(null)
    if (!this.api) {
      this.skillError("Daemon unavailable")
      return null
    }
    try {
      return await this.api.skill(name, this.workspacePath())
    } catch (error) {
      const message = errorSuggestion(error)
      this.skillError(message)
      this.notify(message, "error")
      return null
    }
  }

  async runSkillCommand(name: string, argumentsText: string): Promise<boolean> {
    const skill = await this.skill(name)
    if (!skill) {
      this.notify(`Unknown skill: ${name}`, "warning")
      return false
    }
    const request = argumentsText.trim()
    const body = `# ${skill.name}\n${skill.description}\n\n${skill.content}`
    return this.sendPrompt(request ? `${body}\n\nRequest: ${request}` : body)
  }

  async memory(): Promise<MemoryView | null> {
    this.memoryError(null)
    if (!this.api) {
      this.memoryError("Daemon unavailable")
      return null
    }
    try {
      return await this.api.memory(this.workspacePath())
    } catch (error) {
      const message = errorSuggestion(error)
      this.memoryError(message)
      this.notify(message, "error")
      return null
    }
  }

  async learning() {
    this.learningError(null)
    if (!this.api) {
      this.learningError("Daemon unavailable")
      return null
    }
    try {
      return await this.api.learning(this.workspacePath())
    } catch (error) {
      const message = errorSuggestion(error)
      this.learningError(message)
      this.notify(message, "error")
      return null
    }
  }

  async initMemory(): Promise<void> {
    if (!this.api) {
      this.notify("Daemon unavailable", "error")
      return
    }
    try {
      const result = await this.api.initMemory(this.workspacePath())
      this.notify(
        result.created ? "Created AGENTS.md" : "AGENTS.md already exists",
        result.created ? "success" : "info",
      )
    } catch (error) {
      this.notify(errorSuggestion(error), "error")
    }
  }

  pushHistory(prompt: string): void {
    if (this.promptHistory[this.promptHistory.length - 1] !== prompt)
      this.promptHistory.push(prompt)
    if (this.promptHistory.length > HISTORY_LIMIT)
      this.promptHistory.splice(0, this.promptHistory.length - HISTORY_LIMIT)
    this.historyIndex = this.promptHistory.length
    this.history([...this.promptHistory])
    savePromptHistory(this.workspacePath(), this.promptHistory)
  }

  historyPrevious(): string | null {
    if (this.promptHistory.length === 0) return null
    this.historyIndex = Math.max(0, this.historyIndex - 1)
    return this.promptHistory[this.historyIndex] ?? null
  }

  historyNext(): string | null {
    if (this.promptHistory.length === 0) return null
    this.historyIndex = Math.min(this.promptHistory.length, this.historyIndex + 1)
    return this.promptHistory[this.historyIndex] ?? ""
  }

  private setSessionTitle(sessionId: string, title: string): void {
    this.sessions((current) =>
      current.map((session) => (session.id === sessionId ? { ...session, title } : session)),
    )
  }

  private setSessionStatus(sessionId: string, status: string): void {
    this.sessions((current) =>
      current.map((session) => (session.id === sessionId ? { ...session, status } : session)),
    )
  }

  private startStream(sessionId: string): void {
    if (!this.api) return
    this.flushStreams()
    this.streamAbort?.abort()
    const controller = new AbortController()
    this.streamAbort = controller
    void this.streamLoop(sessionId, controller.signal)
  }

  private async streamLoop(sessionId: string, signal: AbortSignal): Promise<void> {
    if (!this.api) return
    const current = this.scope()
    const ownsStream = () => !signal.aborted && current() && this.session()?.id === sessionId
    while (ownsStream()) {
      try {
        this.connection(this.lastSeq === 0 ? "connecting" : "reconnecting")
        for await (const event of this.api.streamEvents(sessionId, this.lastSeq, signal, () => {
          if (!ownsStream()) return
          this.connection("online")
          this.runtimeError(null)
        })) {
          if (!ownsStream()) return
          this.connection("online")
          this.handleEvent(event)
        }
      } catch (error) {
        if (!ownsStream()) return
        if (error instanceof ApiError && error.status === 409) {
          // The retained replay window expired or the daemon restarted. Reload
          // stored messages, then resume after the bus's advertised snapshot so
          // old deltas are not replayed over hydrated content.
          const details = error.details as { last_seq?: unknown } | undefined
          const after = typeof details?.last_seq === "number" ? details.last_seq : 0
          await this.openSession(sessionId, { after })
          return
        }
        const activeApi = this.api
        if (
          activeApi &&
          typeof activeApi.refreshRuntime === "function" &&
          (await activeApi.refreshRuntime())
        ) {
          // A new daemon may have written a new port/token. Rehydrate this
          // session against the live runtime and let openSession own the stream.
          await this.openSession(sessionId)
          return
        }
        this.connection("reconnecting")
        this.runtimeError(errorSuggestion(error))
        await sleep(800)
      }
      if (!ownsStream()) return
      // A stream that ends cleanly still needs a pause; otherwise the reconnect
      // loop spins on a fast-closing daemon.
      await sleep(200)
    }
  }

  private buddyInputActive(): boolean {
    return Boolean(
      this.dialog() ||
        this.question() ||
        this.permissionSubmitting() ||
        this.questionSubmitting() ||
        this.promptText().length > 0,
    )
  }

  private maybeNotifyBuddy(type: string, data: Record<string, unknown>): void {
    const status = this.buddyStatus()
    if (!status.enabled || !status.notifications || status.muted) return
    const candidate = buddyEventNotification(type, data)
    if (!candidate) return
    const emitted = this.buddyNotifier.consider(candidate, status, this.buddyInputActive())
    if (emitted) this.notify(emitted.message, emitted.tone)
  }

  private handleEvent(event: EventEnvelope): void {
    if (event.session_id && event.session_id !== this.session()?.id) return
    if (Number.isFinite(event.seq)) {
      if (event.seq <= this.lastSeq) return
      this.lastSeq = event.seq
    }
    if (event.id) {
      if (this.seenEventIds.has(event.id)) return
      this.seenEventIds.add(event.id)
      if (this.seenEventIds.size > 4096) {
        const oldest = this.seenEventIds.values().next().value
        if (oldest !== undefined) this.seenEventIds.delete(oldest)
      }
    }
    const data = record(event.data)
    switch (event.type) {
      case "queue.changed": {
        this.applyQueue(event.seq, data.items)
        break
      }
      case "steering.applied":
      case "steering.dropped": {
        const id = text(data.message_id)
        if (!id || this.messages().some((message) => message.id === id)) break
        this.messages((messages) => [
          ...messages,
          {
            id,
            role: "user",
            content: text(data.content),
            reasoning: "",
            streaming: false,
            createdAt: event.ts,
            toolCalls: [],
            diffs: [],
            reasoningOpen: false,
            unapplied: event.type === "steering.dropped",
          },
        ])
        this.scrollTick((tick) => tick + 1)
        break
      }
      case "message.start": {
        this.providerRetry(null)
        if (text(data.role) === "system") {
          const id = text(data.message_id)
          if (id && !this.messages().some((message) => message.id === id)) {
            const content = text(data.content, "Background result")
            const background = liveBackground(data, parseBackgroundResult(content))
            this.messages((current) => [
              ...current,
              {
                id,
                role: "system",
                content,
                reasoning: "",
                streaming: false,
                createdAt: event.ts,
                toolCalls: [],
                diffs: [],
                reasoningOpen: false,
                ...(background ? { background } : {}),
              },
            ])
            this.scrollTick((tick) => tick + 1)
          }
          break
        }
        if (text(data.role) === "user") {
          const id = text(data.message_id)
          if (
            id &&
            data.queued_prompt_id &&
            !this.messages().some((message) => message.id === id)
          ) {
            this.messages((current) => [
              ...current,
              {
                id,
                role: "user",
                content: text(data.content) || "Image message",
                reasoning: "",
                streaming: false,
                createdAt: event.ts,
                toolCalls: [],
                diffs: [],
                reasoningOpen: false,
              },
            ])
            this.scrollTick((tick) => tick + 1)
          } else if (this.queueEventSeq === -1 && this.queuedPrompts().length > 0) {
            this.queuedPrompts((current) => current.slice(1))
          }
        }
        if (text(data.role) !== "assistant" || !text(data.message_id)) break
        const id = text(data.message_id)
        if (this.messages().some((message) => message.id === id)) break
        this.streamBuffers.delete(id)
        this.messages((current) => [
          ...current,
          {
            id,
            role: "assistant",
            content: "",
            reasoning: "",
            streaming: true,
            createdAt: new Date().toISOString(),
            toolCalls: [],
            diffs: [],
            reasoningOpen: false,
          },
        ])
        break
      }
      case "message.delta": {
        this.queueDelta(text(data.message_id), "content", text(data.text))
        break
      }
      case "reasoning.delta": {
        this.queueDelta(text(data.message_id), "reasoning", text(data.text))
        break
      }
      case "message.end": {
        this.flushStreams()
        const id = text(data.message_id)
        if (!id || !this.messages().some((message) => message.id === id)) break
        this.updateMessage(id, (message) => ({ ...message, streaming: false }))
        break
      }
      case "message.reset": {
        const id = text(data.message_id)
        if (!id) break
        this.streamBuffers.delete(id)
        this.updateMessage(id, (message) => ({
          ...message,
          content: "",
          reasoning: "",
          toolCalls: [],
          diffs: [],
          streaming: true,
        }))
        break
      }
      case "tool.start": {
        this.flushStreams()
        this.providerRetry(null)
        const tool: ToolView = {
          id: text(data.tool_call_id, `tool_${Date.now()}`),
          name: sanitizeTerminalText(text(data.name, "tool")),
          summary: sanitizeTerminalText(text(data.arguments_summary)),
          status: "running",
          output: "",
          error: null,
          durationMs: null,
          startedAt: Date.parse(event.ts) || Date.now(),
        }
        // A hydrated call already owns its persisted output/status. Replaying
        // tool.start must not duplicate it or turn a completed tool into running.
        if (
          this.messages().some((message) => message.toolCalls.some((call) => call.id === tool.id))
        )
          break
        this.progressSanitizers.delete(tool.id)
        const messageId = text(data.message_id) || this.activeMessage()?.id || `tool_${tool.id}`
        this.updateMessage(messageId, (message) => ({
          ...message,
          toolCalls: [...message.toolCalls, tool],
        }))
        break
      }
      case "subagent.queued":
      case "subagent.start":
      case "subagent.event":
      case "subagent.end":
      case "job.started":
      case "job.progress":
      case "job.completed": {
        this.applyToolActivity(event.type, data, event.seq)
        break
      }
      case "tool.progress": {
        const id = text(data.tool_call_id)
        if (!id) break
        let sanitizer = this.progressSanitizers.get(id)
        if (!sanitizer) {
          sanitizer = createTerminalStreamSanitizer()
          this.progressSanitizers.set(id, sanitizer)
        }
        const chunk = sanitizer.push(text(data.chunk))
        if (!chunk) break
        this.updateTool(id, (tool) => ({
          ...tool,
          output: boundTail(tool.output + chunk, MAX_LIVE_PROGRESS_CHARS),
        }))
        break
      }
      case "tool.end": {
        const id = text(data.tool_call_id)
        if (id) this.progressSanitizers.delete(id)
        const finish = (tool: ToolView): ToolView => ({
          ...tool,
          status:
            data.status === "ok" || data.status === "skipped" || data.status === "cancelled"
              ? data.status
              : "error",
          output: sanitizeTerminalText(text(data.output)),
          error: data.error ? sanitizeTerminalText(text(data.error)) : null,
          durationMs: number(data.duration_ms),
          edited: data.edited === true,
        })
        const messageId = text(data.message_id)
        if (data.status === "skipped" && id && messageId) {
          this.updateMessage(messageId, (message) => {
            const known = message.toolCalls.some((tool) => tool.id === id)
            return {
              ...message,
              toolCalls: known
                ? message.toolCalls.map((tool) => (tool.id === id ? finish(tool) : tool))
                : [
                    ...message.toolCalls,
                    finish({
                      id,
                      name: sanitizeTerminalText(text(data.name, "tool")),
                      summary: sanitizeTerminalText(text(data.arguments_summary)),
                      status: "skipped",
                      output: "",
                      error: null,
                      durationMs: null,
                    }),
                  ],
            }
          })
        } else {
          this.updateTool(id, finish)
        }
        break
      }
      case "diff": {
        this.flushStreams()
        const block = { path: text(data.path), patch: text(data.patch) }
        const message = this.activeMessage()
        if (message)
          this.updateMessage(message.id, (item) => ({ ...item, diffs: [...item.diffs, block] }))
        break
      }
      case "todo.update": {
        const items = Array.isArray(data.items) ? data.items : []
        this.todos(
          items.map((item, index) => {
            const row = record(item)
            return {
              id: text(row.id, String(index + 1)),
              content: text(row.content),
              status: text(row.status, "pending"),
            }
          }),
        )
        break
      }
      case "permission.request": {
        const attribution = this.eventAttribution(data)
        const tool = text(data.tool)
        const preview = text(data.preview)
        this.enqueuePermission({
          sessionId: this.session()?.id,
          requestId: text(data.request_id),
          toolCallId: text(data.tool_call_id) || undefined,
          tool,
          kind: text(data.kind),
          preview,
          choices: Array.isArray(data.choices)
            ? data.choices.map((choice) => String(choice))
            : ["once", "deny"],
          ...attribution,
        })
        if (attribution.childSessionId) {
          const cleanTool = sanitizeTerminalText(tool || "tool")
          const cleanPreview = sanitizeTerminalText(preview)
            .replace(/\s+/g, " ")
            .trim()
            .slice(0, 200)
          this.updateActorTrace(
            attribution.childSessionId,
            attribution.taskCallId,
            `[waiting] permission: ${cleanTool}${cleanPreview ? ` · ${cleanPreview}` : ""}`,
            "Waiting for permission",
            { type: "permission.request", data },
          )
        }
        break
      }
      case "permission.resolved": {
        const requestId = text(data.request_id)
        const head = this.permission()?.requestId === requestId ? this.permission() : null
        const queued =
          head === null
            ? (this.permissionQueue().find((item) => item.requestId === requestId) ?? null)
            : null
        const eventFields = this.eventAttribution(data)
        const attribution = {
          ...this.attributionFromState(head ?? queued),
          ...eventFields,
        }
        if (head) this.advancePermission()
        else if (queued) this.removeQueuedPermission(requestId)
        if (attribution.childSessionId) {
          const decision = sanitizeTerminalText(text(data.decision))
          const reason = sanitizeTerminalText(text(data.reason))
          const detail = [decision, reason].filter(Boolean).join(" · ")
          this.updateActorTrace(
            attribution.childSessionId,
            attribution.taskCallId,
            `[resolved] permission${detail ? ` · ${detail}` : ""}`,
            "Working",
            { type: "permission.resolved", data },
          )
        }
        break
      }
      case "question.request": {
        const sessionId = this.session()?.id
        const requestId = text(data.request_id)
        if (!sessionId || !requestId || typeof data.question !== "string") break
        const attribution = this.eventAttribution(data)
        const options = Array.isArray(data.options)
          ? data.options.flatMap((option: unknown) =>
              option &&
              typeof option === "object" &&
              "label" in option &&
              typeof option.label === "string"
                ? [
                    {
                      label: option.label,
                      description: "description" in option ? text(option.description) : undefined,
                    },
                  ]
                : [],
            )
          : []
        const header = text(data.header) || undefined
        const question = data.question
        this.setQuestion({
          sessionId,
          request_id: requestId,
          tool_call_id: text(data.tool_call_id) || undefined,
          header,
          question,
          options,
          multiple: data.multiple === true,
          allow_custom: data.allow_custom !== false,
          ...attribution,
        })
        if (attribution.childSessionId) {
          this.updateActorTrace(
            attribution.childSessionId,
            attribution.taskCallId,
            `[waiting] question: ${this.questionTraceLabel(header, question)}`,
            "Waiting for answer",
            { type: "question.request", data },
          )
        }
        break
      }
      case "question.resolved": {
        // Invalidate any overlapping hydration even if the request was not replayed.
        const requestId = text(data.request_id)
        const current = this.question()?.request_id === requestId ? this.question() : null
        const attribution = {
          ...this.attributionFromState(current),
          ...this.eventAttribution(data),
        }
        this.questionRevision += 1
        if (this.question()?.request_id === requestId) this.setQuestion(null)
        if (attribution.childSessionId) {
          const reason = sanitizeTerminalText(text(data.reason))
          this.updateActorTrace(
            attribution.childSessionId,
            attribution.taskCallId,
            `[resolved] question${reason ? ` · ${reason}` : ""}`,
            "Working",
            { type: "question.resolved", data },
          )
        }
        break
      }
      case "background.result": {
        const kind = text(data.kind) === "subagent" ? "Subagent" : "Background job"
        const status = text(data.status, "finished")
        const title = text(data.title)
        this.notify(
          `${kind} ${status}${title ? ` · ${title}` : ""}`,
          status === "completed" ? "info" : "warning",
        )
        break
      }
      case "task.created":
      case "task.started":
      case "task.progress":
      case "task.output":
      case "task.permission_required":
      case "task.completed":
      case "task.failed":
      case "task.cancelled": {
        this.applyTaskEvent(event.type, data)
        break
      }
      case "provider.retry": {
        this.providerRetry({
          attempt: number(data.attempt, 1),
          max: number(data.max_attempts, 1),
          delayMs: Math.max(0, number(data.delay_s) * 1000),
          model: text(data.model),
          code: text(data.code, "retry"),
        })
        break
      }
      case "usage": {
        void this.refreshUsage()
        break
      }
      case "status": {
        const state = text(data.state)
        if (data.phase === "finishing_hooks") this.setRunPhase("finishing hooks")
        const activeId = this.session()?.id
        if (state === "running" || state === "waiting_permission") {
          if (event.turn_id) this.activeRunId(event.turn_id)
          this.running(true)
          if (activeId) this.setSessionStatus(activeId, "running")
        }
        if (state === "idle") {
          this.setRunPhase(null)
          this.clearCancellation()
          this.setQuestion(null)
          this.running(false)
          if (activeId) this.setSessionStatus(activeId, "idle")
        }
        break
      }
      case "run.end": {
        this.clearCancellation()
        this.activeRunId(null)
        this.setRunPhase(null)
        const reason = text(data.reason, "completed")
        this.providerRetry(null)
        this.running(false)
        this.resetPermission()
        this.setQuestion(null)
        const activeId = this.session()?.id
        if (activeId) this.setSessionStatus(activeId, "idle")
        // A completed parent run can leave genuine background work alive;
        // cancellation/failure reconciles still-running owned actors.
        this.cancelRunningTools({ settleActors: reason !== "completed" })
        this.finishStreaming()
        if (reason !== "completed" && reason !== "aborted") {
          const pending = this.pendingRunError
          const detail = pending?.message || text(data.error) || runEndFallback(reason)
          this.runNotice({
            id: ++this.runNoticeId,
            tone: reason === "stalled" || reason === "max_steps" ? "warning" : "error",
            title: pending ? "Run failed" : runEndTitle(reason),
            text: detail,
          })
        }
        this.pendingRunError = null
        if (reason === "aborted") this.clearQueuedPrompts()
        void this.refreshUsage()
        void this.reloadSessions()
        void this.loadFiles(true)
        break
      }
      case "cancelled": {
        this.clearCancellation()
        this.providerRetry(null)
        this.pendingRunError = null
        this.clearQueuedPrompts()
        this.running(false)
        this.resetPermission()
        this.setQuestion(null)
        const activeId = this.session()?.id
        if (activeId) this.setSessionStatus(activeId, "idle")
        this.cancelRunningTools()
        this.finishStreaming()
        void this.reloadSessions()
        void this.loadFiles(true)
        break
      }
      case "error": {
        const code = text(data.code, "error")
        const message = text(data.message, "The run failed without an error message.")
        this.pendingRunError = { code, message }
        this.providerRetry(null)
        this.runNotice({
          id: ++this.runNoticeId,
          tone: "error",
          title: "Run failed",
          text: message,
        })
        const activeId = this.session()?.id
        if (activeId) this.setSessionStatus(activeId, "error")
        this.cancelRunningTools()
        this.finishStreaming()
        break
      }
      case "checkpoint": {
        void this.reloadCheckpoints()
        break
      }
      case "context": {
        const incoming = {
          window: typeof data.context_window === "number" ? data.context_window : null,
          tokens: typeof data.tokens === "number" ? data.tokens : null,
          percent: typeof data.percent === "number" ? data.percent : null,
          estimated: data.estimated === true,
        }
        const current = this.contextState()
        // Provider-reported usage is the canonical reading. Keep it stable when an
        // older daemon or a fallback estimate emits a pre-call approximation.
        if (incoming.estimated && current.tokens !== null && current.estimated !== true) break
        this.contextState(incoming)
        break
      }
      case "verifier": {
        const state = text(data.status)
        const verdict = text(data.verdict)
        if (state === "baseline") this.setRunPhase("checking baseline")
        else if (state === "running") this.setRunPhase("running checks")
        else if (state === "retry") this.setRunPhase("repairing failed checks")
        else {
          this.setRunPhase(null)
          if (verdict === "pre_existing")
            this.notify("Checks still have pre-existing failures", "warning")
          else if (verdict === "unverified") this.notify("Some checks could not finish", "warning")
          else if (state === "failed") this.notify("Verification failed", "warning")
        }
        break
      }
      case "budget.warning": {
        const message = text(data.message)
        if (message) this.notify(message, "warning")
        break
      }
      case "security.taint": {
        const source = text(data.source) || "tool"
        const markers = Array.isArray(data.markers)
          ? data.markers.map((item) => text(item)).filter(Boolean)
          : []
        this.notify(
          `Possible prompt injection in ${source} output${markers.length ? ` (${markers.join(", ")})` : ""}`,
          "warning",
        )
        break
      }
      case "extension.error": {
        const name = text(data.name) || "extension"
        const message = text(data.error) || "failed to load"
        this.notify(`Extension ${name}: ${message}`, "warning")
        break
      }
      case "budget.extended": {
        const next = number(data.new_limit)
        if (next > 0) this.notify(`Step budget extended to ${next} steps`, "info")
        break
      }
      case "completion.check": {
        const status = text(data.status)
        if (status === "retry" && text(data.reason) === "todos")
          this.notify("Reconciling the remaining todo items before finishing", "info")
        if (status === "unfinished") this.notify("Run ended with unfinished items", "warning")
        break
      }
      case "plan": {
        this.notify(`Plan saved to ${text(data.path, ".siwah/plan.md")}`, "success")
        void this.loadPlan()
        break
      }
      default:
        break
    }
    this.maybeNotifyBuddy(event.type, data)
  }

  private updateMessage(id: string, update: (message: UiMessage) => UiMessage): void {
    if (!id) return
    this.messages((current) => {
      const index = current.findIndex((message) => message.id === id)
      if (index < 0) {
        // A delta for an id that was never hydrated belongs to a new message;
        // never append it to an unrelated earlier one.
        const created: UiMessage = {
          id,
          role: "assistant",
          content: "",
          reasoning: "",
          streaming: true,
          createdAt: new Date().toISOString(),
          toolCalls: [],
          diffs: [],
          reasoningOpen: false,
        }
        return [...current, update(created)]
      }
      const updated = update(current[index])
      if (updated === current[index]) return current
      const next = current.slice()
      next[index] = updated
      return next
    })
  }

  private eventAttribution(data: Record<string, unknown>): {
    subagent?: string
    childSessionId?: string
    taskCallId?: string
  } {
    const sessionId = this.session()?.id
    const child = text(data.session_id)
    const childSessionId = child && child !== sessionId ? child : undefined
    const subagent = text(data.subagent) || undefined
    const taskCallId = text(data.task_call_id) || undefined
    return {
      ...(subagent ? { subagent } : {}),
      ...(childSessionId ? { childSessionId } : {}),
      ...(taskCallId ? { taskCallId } : {}),
    }
  }

  private attributionFromState(
    state: { subagent?: string; childSessionId?: string; taskCallId?: string } | null,
  ): { subagent?: string; childSessionId?: string; taskCallId?: string } {
    return {
      ...(state?.subagent ? { subagent: state.subagent } : {}),
      ...(state?.childSessionId ? { childSessionId: state.childSessionId } : {}),
      ...(state?.taskCallId ? { taskCallId: state.taskCallId } : {}),
    }
  }

  private questionTraceLabel(header: string | null | undefined, question: string): string {
    const cleanHeader = sanitizeTerminalText(header ?? "")
      .replace(/\s+/g, " ")
      .trim()
    const cleanQuestion = sanitizeTerminalText(question).replace(/\s+/g, " ").trim()
    return sanitizeTerminalText(
      [cleanHeader, cleanQuestion].filter(Boolean).join(" · ").slice(0, 400),
    )
  }

  private updateActorTrace(
    childId: string | undefined,
    taskCallId: string | undefined,
    entry: string,
    activity?: string,
    event?: { type: string; data: Record<string, unknown> },
  ): void {
    if (!childId) return
    const line = sanitizeTerminalText(entry).trimEnd()
    if (!line) return
    const updateChild = (child: ChildProgress): ChildProgress => {
      const trace = appendActorTrace(child.trace ?? "", line)
      const nextActivity =
        activity && child.status === "running" ? sanitizeTerminalText(activity) : child.activity
      const events = event
        ? applyActorEvent(child.events ?? [], event.type, event.data)
        : child.events
      if (
        trace === (child.trace ?? "") &&
        nextActivity === child.activity &&
        events === child.events
      ) {
        return child
      }
      return {
        ...child,
        trace,
        activity: nextActivity,
        ...(events ? { events } : {}),
      }
    }
    const updateActor = (actor: BackgroundActor): BackgroundActor => {
      const trace = appendActorTrace(actor.trace ?? "", line)
      const nextActivity =
        activity && actor.status === "running" ? sanitizeTerminalText(activity) : actor.activity
      const events = event
        ? applyActorEvent(actor.events ?? [], event.type, event.data)
        : actor.events
      if (
        trace === (actor.trace ?? "") &&
        nextActivity === actor.activity &&
        events === actor.events
      ) {
        return actor
      }
      return {
        ...actor,
        trace,
        activity: nextActivity,
        ...(events ? { events } : {}),
      }
    }
    let found = false
    if (taskCallId) {
      let matched = false
      this.updateTool(taskCallId, (call) => {
        const children = call.children ?? []
        if (!children.some((child) => child.id === childId)) return call
        matched = true
        let changed = false
        const nextChildren = children.map((child) => {
          if (child.id !== childId) return child
          const next = updateChild(child)
          if (next !== child) changed = true
          return next
        })
        return changed ? { ...call, children: nextChildren } : call
      })
      found = matched
    }
    if (!found) {
      let matched = false
      this.messages((current) => {
        let changed = false
        const next = current.map((message) => {
          if (
            !message.toolCalls.some((tool) => tool.children?.some((child) => child.id === childId))
          ) {
            return message
          }
          matched = true
          let messageChanged = false
          const toolCalls = message.toolCalls.map((tool) => {
            if (!tool.children?.some((child) => child.id === childId)) return tool
            let toolChanged = false
            const children = tool.children.map((child) => {
              if (child.id !== childId) return child
              const updated = updateChild(child)
              if (updated !== child) toolChanged = true
              return updated
            })
            if (!toolChanged) return tool
            messageChanged = true
            return { ...tool, children }
          })
          if (!messageChanged) return message
          changed = true
          return { ...message, toolCalls }
        })
        return changed ? next : current
      })
      found = matched
    }
    if (!found) {
      this.backgroundActors((current) => {
        let changed = false
        const next = current.map((actor) => {
          if (actor.id !== childId) return actor
          const updated = updateActor(actor)
          if (updated !== actor) changed = true
          return updated
        })
        return changed ? next : current
      })
    }
  }

  private applyToolActivity(
    type: string,
    data: Record<string, unknown>,
    seq: number,
    options: { hydrated?: boolean } = {},
  ): void {
    const hydrated = options.hydrated === true
    if (
      type === "subagent.queued" ||
      type === "subagent.start" ||
      type === "subagent.event" ||
      type === "subagent.end"
    ) {
      const taskId = text(data.task_call_id)
      const childId = text(data.session_id)
      if (!childId) return
      const nested = text(data.event)
      const tool = record(data.data)
      const snapshotTrace = text(data.trace)
      let activity: string
      let status: ChildProgress["status"] = "running"
      if (type === "subagent.queued") {
        activity = "Queued"
      } else if (type === "subagent.start") {
        activity = "Starting"
      } else if (type === "subagent.end") {
        status =
          data.status === "cancelled"
            ? "cancelled"
            : data.status === "error" || data.error
              ? "error"
              : "completed"
        activity = status === "completed" ? "Done" : status === "cancelled" ? "Cancelled" : "Failed"
      } else if (nested === "tool.start") {
        activity = text(tool.name, "Using tool")
      } else if (nested === "message.start" && tool.role === "assistant") {
        activity = "Working"
      } else if (nested === "job.started") {
        activity = "bash"
      } else if (nested === "job.progress") {
        activity = `bash · ${number(tool.lines_read)} lines`
      } else if (nested === "job.completed") {
        activity = `bash · ${text(tool.status, "done")}`
      } else if (
        [
          "message.delta",
          "message.end",
          "message.reset",
          "tool.progress",
          "tool.end",
          "diff",
          "error",
          "budget.extended",
        ].includes(nested)
      ) {
        // Keep the header stable while the detail trace receives actual deltas.
        activity = ""
      } else if (snapshotTrace) {
        // Hydrated snapshots may carry only the bounded trace for a
        // trace-only update; keep the existing child and activity.
        activity = ""
      } else {
        return
      }
      const eventType = type === "subagent.event" ? nested : type
      const eventPayload = type === "subagent.event" ? tool : data
      const description = sanitizeTerminalText(text(data.description))
      const rawStart = data.start_seq
      const snapshotStart =
        typeof rawStart === "number" && Number.isFinite(rawStart) ? rawStart : undefined
      const nextTrace = (previous?: string) =>
        snapshotTrace
          ? boundedActorText(actorText(snapshotTrace))
          : childTrace(previous ?? "", eventType, eventPayload)
      const terminal = type === "subagent.end"
      const snapshotEvents = Array.isArray(data.events) ? normalizeActorEvents(data.events) : null
      const eventsFor = (previous?: ActorEvent[]): ActorEvent[] | undefined => {
        let next: ActorEvent[] | undefined
        if (snapshotEvents !== null) next = snapshotEvents
        else if (hydrated) next = previous
        else {
          const applied = applyActorEvent(previous ?? [], eventType, eventPayload)
          next = previous === undefined && applied.length === 0 ? undefined : applied
        }
        return terminal && next ? settleActorEvents(next, status) : next
      }
      const resultError = boundedBackgroundActorText(data.error, MAX_BACKGROUND_ACTOR_ERROR)
      if (!taskId) {
        this.backgroundActors((current) => {
          const existing = current.find((actor) => actor.id === childId)
          if (existing && existing.status !== "running") return current
          const actorDescription = description || existing?.description
          const actorEvents = eventsFor(existing?.events)
          const resultFields = actorResultFields(data.text, data.text_truncated, existing)
          const nextActor: BackgroundActor = {
            id: childId,
            startSeq: snapshotStart ?? existing?.startSeq ?? seq,
            name: sanitizeTerminalText(text(data.subagent, existing?.name ?? "Subagent")),
            ...(actorDescription ? { description: actorDescription } : {}),
            status,
            activity: sanitizeTerminalText(activity || existing?.activity || "Working"),
            trace: nextTrace(existing?.trace),
            ...(actorEvents ? { events: actorEvents } : {}),
            ...resultFields,
            ...(resultError
              ? { error: resultError }
              : existing?.error
                ? { error: existing.error }
                : {}),
          }
          const next = existing
            ? current.map((actor) => (actor.id === childId ? nextActor : actor))
            : [...current, nextActor]
          return trimCompletedBackgroundActors(next)
        })
        return
      }
      this.updateTool(taskId, (call) => {
        const children = call.children ?? []
        const current = children.find((child) => child.id === childId)
        if (current && (current.seq >= seq || current.status !== "running")) return call
        const childDescription = description || current?.description
        const childEvents = eventsFor(current?.events)
        const resultFields = actorResultFields(data.text, data.text_truncated, current)
        const next: ChildProgress = {
          id: childId,
          seq,
          startSeq: snapshotStart ?? current?.startSeq ?? seq,
          name: sanitizeTerminalText(text(data.subagent, current?.name ?? "Subagent")),
          ...(childDescription ? { description: childDescription } : {}),
          status,
          activity: sanitizeTerminalText(activity || current?.activity || "Working"),
          trace: nextTrace(current?.trace),
          ...(childEvents ? { events: childEvents } : {}),
          ...resultFields,
          ...(resultError
            ? { error: resultError }
            : current?.error
              ? { error: current.error }
              : {}),
        }
        const replaced = current
          ? children.map((child) => (child.id === childId ? next : child))
          : [...children, next]
        return {
          ...call,
          children: [...replaced].sort(
            (left, right) =>
              left.startSeq - right.startSeq ||
              left.seq - right.seq ||
              left.id.localeCompare(right.id),
          ),
        }
      })
    } else if (
      type === "permission.request" ||
      type === "permission.resolved" ||
      type === "question.request" ||
      type === "question.resolved"
    ) {
      this.applyAttributionSnapshot(type, data, seq, hydrated)
    } else if (type === "job.started" || type === "job.progress" || type === "job.completed") {
      const callId = text(data.tool_call_id)
      const jobId = text(data.id)
      if (!callId || !jobId) return
      const status = data.status
      if (
        status !== "running" &&
        status !== "completed" &&
        status !== "failed" &&
        status !== "killed"
      )
        return
      this.updateTool(callId, (call) => {
        const previous = call.backgroundJob
        if (previous && previous.seq >= seq) return call
        const sameJob = previous?.id === jobId
        const snapshotEvents = Array.isArray(data.events) ? normalizeActorEvents(data.events) : null
        let events: ActorEvent[] | undefined
        if (snapshotEvents !== null) events = snapshotEvents
        else if (hydrated) events = sameJob ? previous?.events : undefined
        else events = applyActorEvent(sameJob ? (previous?.events ?? []) : [], type, data)
        const snapshotCommand =
          typeof data.command === "string"
            ? sanitizeTerminalText(data.command).slice(0, MAX_BACKGROUND_JOB_COMMAND)
            : ""
        const command = snapshotCommand || (sameJob ? previous?.command : undefined)
        return {
          ...call,
          backgroundJob: {
            id: jobId,
            seq,
            status,
            lines: number(data.lines_read),
            exitCode: typeof data.returncode === "number" ? data.returncode : null,
            outputTail:
              typeof data.output_tail === "string"
                ? boundedActorText(actorText(data.output_tail))
                : sameJob
                  ? previous?.outputTail
                  : undefined,
            ...(command ? { command } : {}),
            ...(events ? { events } : {}),
          },
        }
      })
    }
  }

  private applyAttributionSnapshot(
    type: string,
    data: Record<string, unknown>,
    seq: number,
    hydrated = false,
  ): void {
    const childId = text(data.session_id)
    if (!childId) return
    const taskId = text(data.task_call_id)
    const description = sanitizeTerminalText(text(data.description))
    const name = sanitizeTerminalText(text(data.subagent, "Subagent"))
    const rawStart = data.start_seq
    const snapshotStart =
      typeof rawStart === "number" && Number.isFinite(rawStart) ? rawStart : undefined
    const snapshotTrace = text(data.trace)
    const trace = snapshotTrace ? boundedActorText(actorText(snapshotTrace)) : undefined
    const activity = sanitizeTerminalText(
      text(data.activity) ||
        (type === "permission.request"
          ? "Waiting for permission"
          : type === "question.request"
            ? "Waiting for answer"
            : "Working"),
    )
    const rawStatus = text(data.status)
    const status: ChildProgress["status"] =
      rawStatus === "completed" || rawStatus === "cancelled" || rawStatus === "error"
        ? rawStatus
        : "running"
    const resultError = boundedBackgroundActorText(data.error, MAX_BACKGROUND_ACTOR_ERROR)
    const snapshotEvents = Array.isArray(data.events) ? normalizeActorEvents(data.events) : null
    const eventsFor = (previous?: ActorEvent[]): ActorEvent[] | undefined => {
      if (snapshotEvents !== null) return snapshotEvents
      if (hydrated) return previous
      return applyActorEvent(previous ?? [], type, data)
    }
    if (!taskId) {
      this.backgroundActors((current) => {
        const existing = current.find((actor) => actor.id === childId)
        const existingEvents = eventsFor(existing?.events)
        const resultFields = actorResultFields(data.text, data.text_truncated, existing)
        const nextActor: BackgroundActor = {
          id: childId,
          startSeq: snapshotStart ?? existing?.startSeq ?? seq,
          name: name || existing?.name || "Subagent",
          ...(description || existing?.description
            ? { description: description || existing?.description }
            : {}),
          status: existing && existing.status !== "running" ? existing.status : status,
          activity: activity || existing?.activity || "Working",
          ...(trace ? { trace } : existing?.trace ? { trace: existing.trace } : {}),
          ...resultFields,
          ...(resultError
            ? { error: resultError }
            : existing?.error
              ? { error: existing.error }
              : {}),
          ...(existingEvents ? { events: existingEvents } : {}),
        }
        const next = existing
          ? current.map((actor) => (actor.id === childId ? nextActor : actor))
          : [...current, nextActor]
        return trimCompletedBackgroundActors(next)
      })
      return
    }
    this.updateTool(taskId, (call) => {
      const children = call.children ?? []
      const current = children.find((child) => child.id === childId)
      if (current && (current.seq >= seq || current.status !== "running")) return call
      const currentEvents = eventsFor(current?.events)
      const resultFields = actorResultFields(data.text, data.text_truncated, current)
      const next: ChildProgress = {
        id: childId,
        seq,
        startSeq: snapshotStart ?? current?.startSeq ?? seq,
        name: name || current?.name || "Subagent",
        ...(description || current?.description
          ? { description: description || current?.description }
          : {}),
        status: current?.status === "running" ? "running" : status,
        activity: activity || current?.activity || "Working",
        ...(trace ? { trace } : current?.trace ? { trace: current.trace } : {}),
        ...resultFields,
        ...(resultError ? { error: resultError } : current?.error ? { error: current.error } : {}),
        ...(currentEvents ? { events: currentEvents } : {}),
      }
      const replaced = current
        ? children.map((child) => (child.id === childId ? next : child))
        : [...children, next]
      return {
        ...call,
        children: [...replaced].sort(
          (left, right) =>
            left.startSeq - right.startSeq ||
            left.seq - right.seq ||
            left.id.localeCompare(right.id),
        ),
      }
    })
  }

  private updateTool(id: string, update: (tool: ToolView) => ToolView): void {
    this.messages((current) => {
      const messageIndex = current.findIndex((message) =>
        message.toolCalls.some((tool) => tool.id === id),
      )
      if (messageIndex < 0) return current
      const message = current[messageIndex]
      const toolIndex = message.toolCalls.findIndex((tool) => tool.id === id)
      const tool = message.toolCalls[toolIndex]
      const next = update(tool)
      if (next === tool) return current
      const toolCalls = message.toolCalls.slice()
      toolCalls[toolIndex] = next
      const messages = current.slice()
      messages[messageIndex] = { ...message, toolCalls }
      return messages
    })
  }
}

export function hydrateMessages(records: ChatMessage[], running = false): UiMessage[] {
  const messages: UiMessage[] = []
  const byToolId = new Map<string, ToolView>()
  const knownOutcomes = new Set<string>()
  const activeId = running
    ? records.filter((record) => record.role === "assistant").at(-1)?.id
    : null
  for (const record of records) {
    if (record.role === "system") {
      const content = record.content ?? ""
      const parsed = parseBackgroundResult(content)
      messages.push({
        id: record.id,
        role: "system",
        content,
        reasoning: "",
        streaming: false,
        createdAt: record.created_at,
        toolCalls: [],
        diffs: [],
        reasoningOpen: false,
        ...(parsed ? { background: backgroundFromDisplay(parsed) } : {}),
      })
      continue
    }
    if (record.role === "user") {
      messages.push({
        id: record.id,
        role: "user",
        content: record.content ?? "",
        reasoning: "",
        streaming: false,
        createdAt: record.created_at,
        toolCalls: [],
        diffs: [],
        reasoningOpen: false,
        unapplied: record.delivery === "unapplied",
        images: (record.attachments ?? []).map((item, index) => ({
          ...item,
          id: `${record.id}_img_${index}`,
        })),
      })
      continue
    }
    if (record.role === "assistant") {
      const tools: ToolView[] = (record.tool_calls ?? []).flatMap((call) => {
        if (byToolId.has(call.id)) return []
        const outcome = record.tool_outcomes?.[call.id]
        const fullOutput = record.tool_outputs?.[call.id]
        if (outcome) knownOutcomes.add(call.id)
        const status =
          outcome?.status ??
          (fullOutput !== undefined ? "ok" : record.id === activeId ? "running" : "cancelled")
        const started = Date.parse(record.created_at)
        const tool: ToolView = {
          id: call.id,
          name: sanitizeTerminalText(call.name),
          summary: sanitizeTerminalText(formatToolArguments(call.name, call.arguments ?? {})),
          status,
          output: sanitizeTerminalText(fullOutput ?? ""),
          error: outcome?.error == null ? null : sanitizeTerminalText(outcome.error),
          durationMs: outcome?.duration_ms ?? null,
          ...(status === "running" && Number.isFinite(started) ? { startedAt: started } : {}),
          edited: record.tool_edited?.[call.id] ?? false,
        }
        byToolId.set(tool.id, tool)
        return [tool]
      })
      messages.push({
        id: record.id,
        role: "assistant",
        content: record.content ?? "",
        reasoning: record.reasoning ?? "",
        streaming: false,
        createdAt: record.created_at,
        toolCalls: tools,
        diffs: (record.diffs ?? []).map((diff) => ({ path: diff.path, patch: diff.patch })),
        reasoningOpen: false,
      })
      continue
    }
    if (record.role === "tool" && record.tool_call_id) {
      const tool = byToolId.get(record.tool_call_id)
      if (tool) {
        if (!tool.output) tool.output = sanitizeTerminalText(record.content ?? "")
        if (!knownOutcomes.has(tool.id)) tool.status = "ok"
      }
    }
  }
  return messages
}

function todosFromSession(session: Session): TodoItem[] {
  const raw = session.metadata?.todos
  if (!Array.isArray(raw)) return []
  return raw.map((item, index) => {
    const row = record(item)
    return {
      id: text(row.id, String(index + 1)),
      content: text(row.content),
      status: text(row.status, "pending"),
    }
  })
}
