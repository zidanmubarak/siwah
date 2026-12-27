/**
 * Typed local daemon client. The generated OpenAPI types are the wire contract.
 */

import { readFile } from "node:fs/promises"
import { homedir } from "node:os"
import { join } from "node:path"

import type { components } from "./schema"

type Schemas = components["schemas"]

export const SUPPORTED_PROTOCOL = "0.1"

export type Session = Schemas["SessionResponse"]
export type ChatMessage = Schemas["MessageView"]
export type Usage = Schemas["UsageResponse"]
export type Meta = Schemas["MetaResponse"]
export type ModelCatalog = Schemas["ModelCatalogResponse"]
export type EventEnvelope = Schemas["EventEnvelope"]
export type PermissionChoice = "once" | "session" | "always" | "deny"
export type QuestionRequest = Schemas["QuestionRequest"]
export type CreateSession = Schemas["CreateSessionRequest"]
export type UpdateSession = Schemas["UpdateSessionRequest"]
type ShellResult = Schemas["ShellResponse"]
export type AuthStatus = Schemas["AuthStatusResponse"]
export type ChatGPTAccount = Schemas["ChatGPTAccount"]
type ForkResult = Schemas["ForkSessionResponse"]
export type SkillList = Schemas["SkillListResponse"]
export type SkillContent = Schemas["SkillContentResponse"]
type LearningGraph = Schemas["LearningGraphResponse"]
export type MemoryView = Schemas["MemoryResponse"]
type InitMemory = Schemas["InitMemoryResponse"]
type QuickNote = Schemas["QuickNoteResponse"]
export type Checkpoint = Schemas["CheckpointSummary"]
type CheckpointList = Schemas["CheckpointListResponse"]
type RewindResult = Schemas["RewindResponse"]
type CompactResult = Schemas["CompactResponse"]
export type PlanView = Schemas["PlanResponse"]
type ToolOutput = Schemas["ToolOutputResponse"]
export type UpdateStatus = Schemas["UpdateStatusResponse"]
type UpdateApply = Schemas["UpdateApplyResponse"]
type EffortResponse = Schemas["EffortResponse"]
export type McpServerStatus = Schemas["McpServerStatus"]
export type McpStatus = Schemas["McpStatusResponse"]
export type TeamBoard = Schemas["TeamBoardResponse"]
export type TaskView = Schemas["TaskView"]
export type TaskOutput = Schemas["TaskOutputResponse"]
export type ContextBreakdown = Schemas["ContextBreakdownResponse"]
export type BranchSummary = Schemas["BranchSummaryResponse"]
export type MessageAttachment = Schemas["MessageAttachment"]
export type BuddyStatus = Schemas["BuddyStatus"]
export type BuddyChatRequest = Schemas["BuddyChatRequest"]
export type BuddyChatResponse = Schemas["BuddyChatResponse"]
export type BuddyHistoryItem = Schemas["BuddyHistoryItem"]
type SessionExport = Schemas["SessionExportResponse"]
export type ExportFormat = "markdown" | "json" | "jsonl" | "html" | "patch" | "handoff"

export type RuntimeConfig = {
  baseUrl: string
  token: string
  home: string
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly details?: unknown,
  ) {
    super(message)
    this.name = "ApiError"
  }
}

class RuntimeMissingError extends Error {
  constructor(readonly runtimeFile: string) {
    super(
      `siwah daemon is not running. Start it with \`siwah serve\`, or set SIWAH_SERVER/SIWAH_TOKEN.`,
    )
    this.name = "RuntimeMissingError"
  }
}

export async function resolveRuntimeFromFile(): Promise<RuntimeConfig> {
  const home = process.env.SIWAH_HOME ?? join(homedir(), ".siwah")
  const runtimeFile = join(home, "runtime.json")
  let raw: string
  try {
    raw = await readFile(runtimeFile, "utf8")
  } catch {
    throw new RuntimeMissingError(runtimeFile)
  }
  const parsed = JSON.parse(raw) as {
    host?: string
    port?: number
    token?: string
  }
  if (!parsed.host || !parsed.port || !parsed.token) {
    throw new RuntimeMissingError(runtimeFile)
  }
  const host = parsed.host === "0.0.0.0" || parsed.host === "::" ? "127.0.0.1" : parsed.host
  return {
    baseUrl: `http://${host}:${parsed.port}`,
    token: parsed.token,
    home,
  }
}

export async function resolveRuntime(): Promise<RuntimeConfig> {
  const explicitServer = process.env.SIWAH_SERVER
  const explicitToken = process.env.SIWAH_TOKEN
  if (explicitServer && explicitToken) {
    const home = process.env.SIWAH_HOME ?? join(homedir(), ".siwah")
    return {
      baseUrl: explicitServer.replace(/\/+$/, ""),
      token: explicitToken,
      home,
    }
  }
  return resolveRuntimeFromFile()
}

export type ParsedApiError = {
  code: string
  message: string
  details?: unknown
}

/**
 * FastAPI uses `detail` for HTTPException payloads; older siwah handlers used
 * `error`. Accept both and keep validation arrays readable.
 */
export function parseApiError(
  status: number,
  statusText: string,
  payload: unknown,
): ParsedApiError {
  let code = `http_${status}`
  let message = statusText || `HTTP ${status}`
  let details: unknown
  if (payload && typeof payload === "object") {
    const body = payload as { error?: unknown; detail?: unknown }
    const detail = body.error ?? body.detail
    if (typeof detail === "string") {
      message = detail
    } else if (Array.isArray(detail)) {
      const first = detail[0] as { msg?: unknown; loc?: unknown } | undefined
      message = typeof first?.msg === "string" ? first.msg : "Validation failed"
      details = detail
    } else if (detail && typeof detail === "object") {
      const record = detail as { code?: unknown; message?: unknown }
      if (typeof record.code === "string") code = record.code
      if (typeof record.message === "string") message = record.message
      details = detail
    }
  }
  return { code, message, details }
}

function isTransportError(error: unknown): boolean {
  if (error instanceof TypeError) return true
  return error instanceof Error && /fetch failed|ECONNREFUSED|ECONNRESET/i.test(error.message)
}

function isConnectionRefused(error: unknown): boolean {
  return error instanceof Error && /ECONNREFUSED/i.test(error.message)
}

export class SiwahApi {
  constructor(
    public runtime: RuntimeConfig,
    private readonly refreshRuntimeConfig?: () => Promise<RuntimeConfig | null>,
  ) {}

  async refreshRuntime(): Promise<boolean> {
    if (!this.refreshRuntimeConfig) return false
    try {
      const runtime = await this.refreshRuntimeConfig()
      if (!runtime) return false
      this.runtime = runtime
      return true
    } catch {
      return false
    }
  }

  private headers(extra?: HeadersInit): Headers {
    const headers = new Headers(extra)
    headers.set("Authorization", `Bearer ${this.runtime.token}`)
    headers.set("X-Siwah-Protocol", SUPPORTED_PROTOCOL)
    if (!headers.has("Accept")) headers.set("Accept", "application/json")
    return headers
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    try {
      return await this.requestOnce<T>(path, init)
    } catch (error) {
      const method = (init?.method ?? "GET").toUpperCase()
      const safeToRetry = method === "GET" || method === "HEAD" || isConnectionRefused(error)
      if (!isTransportError(error) || !safeToRetry || !(await this.refreshRuntime())) {
        throw error
      }
      return await this.requestOnce<T>(path, init)
    }
  }

  private async requestOnce<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await fetch(`${this.runtime.baseUrl}${path}`, {
      ...init,
      headers: this.headers(init?.headers),
    })
    if (!response.ok) {
      let payload: unknown
      try {
        payload = await response.json()
      } catch {
        // Keep the HTTP fallback text.
      }
      const parsed = parseApiError(response.status, response.statusText, payload)
      throw new ApiError(parsed.message, response.status, parsed.code, parsed.details)
    }
    if (response.status === 204) return undefined as T
    return (await response.json()) as T
  }

  meta() {
    return this.request<Schemas["MetaResponse"]>("/v1/meta")
  }

  updateStatus(refresh = false) {
    return this.request<UpdateStatus>(`/v1/update${refresh ? "?refresh=true" : ""}`)
  }

  applyUpdate() {
    return this.request<UpdateApply>("/v1/update", { method: "POST" })
  }

  health() {
    return this.request<Schemas["OkResponse"]>("/v1/health")
  }

  sessions() {
    return this.request<Schemas["SessionListResponse"]>("/v1/sessions")
  }

  session(sessionId: string, signal?: AbortSignal) {
    return this.request<Session>(`/v1/sessions/${encodeURIComponent(sessionId)}`, { signal })
  }

  team(sessionId: string) {
    return this.request<TeamBoard>(`/v1/sessions/${encodeURIComponent(sessionId)}/team`)
  }

  tasks(sessionId: string, options: { includeTerminal?: boolean; limit?: number } = {}) {
    const query = new URLSearchParams()
    if (options.includeTerminal === false) query.set("include_terminal", "false")
    if (options.limit !== undefined) query.set("limit", String(options.limit))
    const suffix = query.toString() ? `?${query.toString()}` : ""
    return this.request<Schemas["TaskListResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/tasks${suffix}`,
    )
  }

  task(sessionId: string, taskId: string) {
    return this.request<TaskView>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/tasks/${encodeURIComponent(taskId)}`,
    )
  }

  taskOutput(sessionId: string, taskId: string, offset = 0, limit = 200_000) {
    const query = new URLSearchParams({ offset: String(offset), limit: String(limit) })
    return this.request<TaskOutput>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/tasks/${encodeURIComponent(taskId)}/output?${query.toString()}`,
    )
  }

  cancelTask(sessionId: string, taskId: string) {
    return this.request<TaskView>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/tasks/${encodeURIComponent(taskId)}/cancel`,
      { method: "POST" },
    )
  }

  createSession(body: CreateSession) {
    return this.request<Session>("/v1/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  }

  messages(sessionId: string) {
    return this.request<Schemas["MessageListResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/messages`,
    )
  }

  exportSession(sessionId: string, format: ExportFormat) {
    return this.request<SessionExport>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/export?format=${format}`,
    )
  }

  usage(sessionId: string) {
    return this.request<Usage>(`/v1/sessions/${encodeURIComponent(sessionId)}/usage`)
  }

  contextBreakdown(sessionId: string) {
    return this.request<ContextBreakdown>(`/v1/sessions/${encodeURIComponent(sessionId)}/context`)
  }

  branchSummary(sessionId: string) {
    return this.request<BranchSummary>(`/v1/sessions/${encodeURIComponent(sessionId)}/summary`)
  }

  updateSession(sessionId: string, body: UpdateSession) {
    return this.request<Session>(`/v1/sessions/${encodeURIComponent(sessionId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  }

  forkSession(sessionId: string, title?: string, checkpointId?: string) {
    return this.request<ForkResult>(`/v1/sessions/${encodeURIComponent(sessionId)}/fork`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, checkpoint_id: checkpointId }),
    })
  }

  checkpoints(sessionId: string) {
    return this.request<CheckpointList>(`/v1/sessions/${encodeURIComponent(sessionId)}/checkpoints`)
  }

  changes(
    sessionId: string,
    scope: "turn" | "workspace" | "restore",
    checkpointId?: string,
    filePath?: string,
    end?: string,
  ) {
    const query = new URLSearchParams({ scope })
    if (checkpointId) query.set("checkpoint_id", checkpointId)
    if (filePath !== undefined) query.set("file_path", filePath)
    if (end) query.set("end_checkpoint_id", end)
    return this.request<Schemas["ChangesResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/changes?${query}`,
    )
  }

  selectedUndo(sessionId: string, body: Schemas["SelectedUndoRequest"]) {
    return this.request<Schemas["SelectedUndoResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/changes/undo`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    )
  }

  createCheckpoint(sessionId: string, label?: string) {
    return this.request<Checkpoint>(`/v1/sessions/${encodeURIComponent(sessionId)}/checkpoints`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label }),
    })
  }

  rewind(sessionId: string, body: Schemas["RewindRequest"]) {
    return this.request<RewindResult>(`/v1/sessions/${encodeURIComponent(sessionId)}/rewind`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  }

  compact(sessionId: string) {
    return this.request<CompactResult>(`/v1/sessions/${encodeURIComponent(sessionId)}/compact`, {
      method: "POST",
    })
  }

  plan(sessionId: string) {
    return this.request<PlanView>(`/v1/sessions/${encodeURIComponent(sessionId)}/plan`)
  }

  toolOutput(sessionId: string, toolCallId: string) {
    return this.request<ToolOutput>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/tool_calls/${encodeURIComponent(toolCallId)}`,
    )
  }

  permissionMode() {
    return this.request<{ mode: string }>("/v1/permissions/mode")
  }

  setPermissionMode(mode: "ask" | "auto-edit" | "yolo") {
    return this.request<{ mode: string }>("/v1/permissions/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    })
  }

  mcpStatus(refresh = true) {
    return this.request<McpStatus>(`/v1/mcp?refresh=${refresh ? "true" : "false"}`)
  }

  restartMcp(name: string) {
    return this.request<McpServerStatus>(`/v1/mcp/${encodeURIComponent(name)}/restart`, {
      method: "POST",
    })
  }

  timing(sessionId: string) {
    return this.request<Schemas["RunTimingResponse"] | null>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/timing`,
    )
  }

  steer(sessionId: string, runId: string, content: string) {
    return this.request<Schemas["SendMessageResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/messages`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, steer_run_id: runId }),
      },
    )
  }

  buddyChat(sessionId: string, body: BuddyChatRequest) {
    return this.request<BuddyChatResponse>(`/v1/sessions/${encodeURIComponent(sessionId)}/buddy`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
  }

  sendMessage(sessionId: string, content: string, attachments: MessageAttachment[] = []) {
    return this.request<Schemas["SendMessageResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/messages`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, attachments }),
      },
    )
  }

  abort(sessionId: string) {
    return this.request<Schemas["OkResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/abort`,
      { method: "POST", signal: AbortSignal.timeout(3000) },
    )
  }

  removeQueuedPrompt(sessionId: string, promptId: string) {
    return this.request<Schemas["QueuedPromptResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/queue/${encodeURIComponent(promptId)}`,
      { method: "DELETE" },
    )
  }

  resolveCorrection(sessionId: string, messageId: string) {
    return this.request<{ resolved: boolean }>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/corrections/${encodeURIComponent(messageId)}`,
      { method: "DELETE" },
    )
  }

  decidePermission(
    sessionId: string,
    requestId: string,
    decision: PermissionChoice,
    reason?: string,
  ) {
    return this.request<Schemas["PermissionDecisionResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/permissions/${encodeURIComponent(requestId)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision, reason }),
      },
    )
  }

  pendingQuestion(sessionId: string) {
    return this.request<QuestionRequest | null>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/question`,
    )
  }

  answerQuestion(sessionId: string, requestId: string, answer: string | null) {
    const reply: Schemas["QuestionReply"] =
      answer === null ? { dismissed: true } : { answer, dismissed: false }
    return this.request<Schemas["OkResponse"]>(
      `/v1/sessions/${encodeURIComponent(sessionId)}/questions/${encodeURIComponent(requestId)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reply),
      },
    )
  }

  models(provider?: string) {
    const suffix = provider ? `?provider=${encodeURIComponent(provider)}` : ""
    return this.request<ModelCatalog>(`/v1/models${suffix}`)
  }

  files(sessionId: string, limit = 500) {
    return this.request<Schemas["FileListResponse"]>(
      `/v1/files?session_id=${encodeURIComponent(sessionId)}&limit=${limit}`,
    )
  }

  filesForCwd(cwd: string, limit = 500) {
    return this.request<Schemas["FileListResponse"]>(
      `/v1/files?cwd=${encodeURIComponent(cwd)}&limit=${limit}`,
    )
  }

  authStatus() {
    return this.request<AuthStatus>("/v1/auth/status")
  }

  skills(cwd?: string) {
    return this.request<SkillList>(
      `/v1/harness/skills${cwd ? `?cwd=${encodeURIComponent(cwd)}` : ""}`,
    )
  }

  skill(name: string, cwd?: string) {
    return this.request<SkillContent>(
      `/v1/harness/skills/${encodeURIComponent(name)}${cwd ? `?cwd=${encodeURIComponent(cwd)}` : ""}`,
    )
  }

  learning(cwd?: string) {
    return this.request<LearningGraph>(
      `/v1/harness/learning${cwd ? `?cwd=${encodeURIComponent(cwd)}` : ""}`,
    )
  }

  memory(cwd: string) {
    return this.request<MemoryView>(`/v1/harness/memory?cwd=${encodeURIComponent(cwd)}`)
  }

  initMemory(cwd: string) {
    return this.request<InitMemory>("/v1/harness/init", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cwd }),
    })
  }

  quickNote(content: string) {
    return this.request<QuickNote>("/v1/harness/note", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    })
  }

  ensureProviders() {
    return this.request<AuthStatus>("/v1/providers/defaults", { method: "POST" })
  }

  authLogin(provider: string, apiKey: string) {
    return this.request<Schemas["OkResponse"]>("/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, api_key: apiKey }),
    })
  }

  startBrowserLogin(provider: string, clientId?: string) {
    return this.request<Schemas["AuthBrowserStartResponse"]>(
      `/v1/auth/browser/${encodeURIComponent(provider)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ client_id: clientId }),
      },
    )
  }

  finishBrowserLogin(provider: string, flowId: string, code?: string) {
    return this.request<Schemas["OkResponse"]>(
      `/v1/auth/browser/${encodeURIComponent(provider)}/complete`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ flow_id: flowId, code }),
      },
    )
  }

  chatGPTAccounts() {
    return this.request<Schemas["ChatGPTAccountsResponse"]>("/v1/auth/chatgpt/accounts")
  }

  chatGPTSignOut(clientId: string) {
    return this.request<Schemas["ChatGPTSignOutResponse"]>("/v1/auth/chatgpt/sign-out", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_id: clientId }),
    })
  }

  setDefaultEffort(effort: string) {
    return this.request<EffortResponse>("/v1/agent/effort", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ effort }),
    })
  }

  shell(sessionId: string, command: string, approved = false, timeoutS = 120) {
    return this.request<ShellResult>(`/v1/sessions/${encodeURIComponent(sessionId)}/shell`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ command, approved, timeout_s: timeoutS }),
    })
  }

  commands(cwd?: string) {
    return this.request<{ commands: Array<{ name: string; description: string; body: string }> }>(
      `/v1/commands${cwd ? `?cwd=${encodeURIComponent(cwd)}` : ""}`,
    )
  }

  /**
   * SSE is a fetch stream, not EventSource, because EventSource cannot send the
   * local bearer token or a Last-Event-ID header on all platforms.
   */
  async *streamEvents(
    sessionId: string,
    after = 0,
    signal?: AbortSignal,
    onOpen?: () => void,
  ): AsyncGenerator<EventEnvelope> {
    const response = await fetch(
      `${this.runtime.baseUrl}/v1/sessions/${encodeURIComponent(sessionId)}/events?after=${after}`,
      {
        headers: this.headers({
          Accept: "text/event-stream",
          ...(after > 0 ? { "Last-Event-ID": String(after) } : {}),
        }),
        signal,
      },
    )
    if (!response.ok || !response.body) {
      let payload: unknown
      try {
        payload = await response.json()
      } catch {
        // Keep the HTTP fallback text.
      }
      const parsed = parseApiError(response.status, response.statusText, payload)
      throw new ApiError(parsed.message, response.status, parsed.code, parsed.details)
    }
    onOpen?.()
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ""
    let pendingCr = false
    let finished = false
    try {
      while (true) {
        const { done, value } = await reader.read()
        if (done) {
          finished = true
          break
        }
        // CRLF may straddle reads, just as a UTF-8 code point may. Normalize
        // incrementally, including the standalone CR accepted by SSE.
        const chunk = decoder.decode(value, { stream: true })
        for (const character of chunk) {
          if (pendingCr && character === "\n") {
            pendingCr = false
            continue
          }
          pendingCr = character === "\r"
          buffer += pendingCr ? "\n" : character
        }
        let boundary = buffer.indexOf("\n\n")
        while (boundary >= 0) {
          const frame = buffer.slice(0, boundary)
          buffer = buffer.slice(boundary + 2)
          const event = parseFrame(frame)
          if (event) yield event
          boundary = buffer.indexOf("\n\n")
        }
      }
    } finally {
      try {
        if (!finished) await reader.cancel()
      } finally {
        reader.releaseLock()
      }
    }
  }
}

function parseFrame(frame: string): EventEnvelope | null {
  const data: string[] = []
  for (const line of frame.split("\n")) {
    if (line.startsWith(":")) continue
    if (line.startsWith("data:")) data.push(line.slice(5).trimStart())
  }
  if (data.length === 0) return null
  try {
    return JSON.parse(data.join("\n")) as EventEnvelope
  } catch {
    return null
  }
}

export function errorSuggestion(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429 || error.code === "provider_rate_limited") {
      return "Allowance or rate limit reached. Check /cost or switch model with /models."
    }
    if (error.status === 401) return "The local daemon token is invalid. Restart `siwah serve`."
    if (error.status === 409) return "A run or permission is already pending. Resolve it first."
    if (error.status >= 500) return "The daemon or provider failed. Retry, or run `siwah doctor`."
    return error.message
  }
  if (error instanceof RuntimeMissingError) {
    return "Start the daemon with `siwah serve`, then reopen the TUI."
  }
  return error instanceof Error ? error.message : String(error)
}
