/**
 * Read-only Buddy contracts and deterministic notification rules. The daemon
 * owns all model calls, bounds, redaction, and tool policy.
 */

import {
  ApiError,
  type BuddyChatRequest,
  type BuddyHistoryItem,
  type BuddyStatus,
  type Meta,
} from "./api/client"
import { sanitizeTerminalText } from "./terminalText"

export type BuddyTone = "info" | "success" | "warning" | "error"

export type BuddyTurn = {
  question: string
  reply: string
  provider: string
  model: string
  readOnly: boolean
  handoffAvailable: boolean
}

export type BuddyErrorInfo = {
  code: string
  message: string
  retryable: boolean
}

export type BuddyEventNotification = {
  key: string
  message: string
  tone: BuddyTone
}

export const BUDDY_MESSAGE_LIMIT = 8_000
export const BUDDY_SELECTED_LIMIT = 8_000
export const BUDDY_HISTORY_LIMIT = 12
export const BUDDY_HISTORY_CHARS = 4_000
export const BUDDY_REPLY_LIMIT = 8_000
export const MAX_BUDDY_TURNS = 6
export const BUDDY_HANDOFF_LIMIT = 4_000
export const BUDDY_DISABLED_MESSAGE =
  "Buddy is disabled. Set [buddy] enabled = true in config.toml."
export const BUDDY_DISABLED_ROLE_HINT =
  'Optional: pin a dedicated model with [roles] buddy = "provider/model-id".'

export const DEFAULT_BUDDY_STATUS: BuddyStatus = {
  enabled: false,
  visible: true,
  notifications: false,
  muted: false,
  notification_frequency: "normal",
  style: "minimal",
  read_only: true,
}

export const BUDDY_NOTIFICATION_INTERVALS: Record<BuddyStatus["notification_frequency"], number> = {
  low: 180_000,
  normal: 60_000,
  high: 15_000,
}

export const BUDDY_NOTIFICATION_DEDUPE_MS = 300_000

export function normalizeBuddyStatus(value: Partial<BuddyStatus> | null | undefined): BuddyStatus {
  return {
    enabled: value?.enabled === true,
    visible: value?.visible !== false,
    notifications: value?.notifications === true,
    muted: value?.muted === true,
    notification_frequency:
      value?.notification_frequency === "high" || value?.notification_frequency === "low"
        ? value.notification_frequency
        : "normal",
    style: value?.style === "sprite" ? "sprite" : "minimal",
    read_only: true,
  }
}

export function buddyStatusFromMeta(meta: Meta | null | undefined): BuddyStatus {
  return normalizeBuddyStatus(meta?.buddy ?? null)
}

export function clipBuddyText(value: string | null | undefined, limit: number): string {
  const clean = sanitizeTerminalText(value ?? "").trim()
  if (limit <= 0) return ""
  if (clean.length <= limit) return clean
  const suffix = "...[truncated]"
  if (limit <= suffix.length) return clean.slice(0, limit)
  const head = clean.slice(0, limit - suffix.length).trimEnd()
  return `${head}${suffix}`.slice(0, limit)
}

export function buildBuddyHistory(turns: readonly BuddyTurn[]): BuddyHistoryItem[] {
  const history: BuddyHistoryItem[] = []
  for (const turn of turns) {
    const question = clipBuddyText(turn.question, BUDDY_HISTORY_CHARS)
    const reply = clipBuddyText(turn.reply, BUDDY_HISTORY_CHARS)
    if (question) history.push({ role: "user", content: question })
    if (reply) history.push({ role: "assistant", content: reply })
  }
  return history.slice(-BUDDY_HISTORY_LIMIT)
}

export function buildBuddyRequest(
  question: string,
  options: {
    selectedContext?: string | null
    turns?: readonly BuddyTurn[]
  } = {},
): BuddyChatRequest | null {
  const message = clipBuddyText(question, BUDDY_MESSAGE_LIMIT)
  if (!message) return null
  const request: BuddyChatRequest = { message }
  const selected = clipBuddyText(options.selectedContext ?? "", BUDDY_SELECTED_LIMIT)
  if (selected) request.selected_context = selected
  const history = buildBuddyHistory(options.turns ?? [])
  if (history.length > 0) request.history = history
  return request
}

export function buddyErrorInfo(error: unknown): BuddyErrorInfo {
  if (error instanceof ApiError) {
    const details =
      error.details && typeof error.details === "object"
        ? (error.details as { retryable?: unknown })
        : undefined
    const retryable = details?.retryable === true
    const message = clipBuddyText(error.message, 600)
    switch (error.code) {
      case "buddy_disabled":
        return {
          code: error.code,
          message: message || BUDDY_DISABLED_MESSAGE,
          retryable: false,
        }
      case "buddy_provider_error":
        return {
          code: error.code,
          message: message || "Buddy provider request failed.",
          retryable,
        }
      case "buddy_unavailable":
        return {
          code: error.code,
          message: message || "Buddy is unavailable right now.",
          retryable: false,
        }
      case "session_not_found":
        return {
          code: error.code,
          message: "This session no longer exists.",
          retryable: false,
        }
      case "runtime_unavailable":
        return {
          code: error.code,
          message: "Daemon unavailable. Start `siwah serve` and retry.",
          retryable: false,
        }
      case "unauthorized":
        return {
          code: error.code,
          message: "The local daemon token is invalid. Restart `siwah serve`.",
          retryable: false,
        }
      default:
        return {
          code: error.code || `http_${error.status}`,
          message: message || `Buddy request failed (HTTP ${error.status}).`,
          retryable,
        }
    }
  }
  if (
    error instanceof Error &&
    /fetch failed|ECONNREFUSED|ECONNRESET|network|socket/i.test(error.message)
  ) {
    return {
      code: "buddy_transport_error",
      message: "Could not reach the daemon. Start `siwah serve` and retry.",
      retryable: true,
    }
  }
  return {
    code: "buddy_error",
    message:
      clipBuddyText(error instanceof Error ? error.message : String(error), 600) ||
      "Buddy request failed.",
    retryable: false,
  }
}

export function buddyEventNotification(
  type: string,
  data: Record<string, unknown>,
): BuddyEventNotification | null {
  const value = (key: string) => (typeof data[key] === "string" ? data[key] : "")
  if (type === "task.completed") {
    return {
      key: `task.completed:${value("id") || "task"}`,
      message: "Buddy: A background task completed.",
      tone: "info",
    }
  }
  if (type === "task.failed") {
    return {
      key: `task.failed:${value("id") || "task"}`,
      message: "Buddy: A background task failed.",
      tone: "warning",
    }
  }
  if (type === "permission.request") {
    return {
      key: `permission.request:${value("request_id") || "pending"}`,
      message: "Buddy: A permission request is waiting.",
      tone: "warning",
    }
  }
  if (type !== "verifier") return null
  const state = value("status")
  if (!state || state === "baseline" || state === "running" || state === "retry") return null
  const verdict = value("verdict")
  if (verdict === "passed") {
    return {
      key: "verifier:passed",
      message: "Buddy: Verification passed.",
      tone: "success",
    }
  }
  if (verdict === "failed" || (verdict === "" && state === "failed")) {
    return {
      key: "verifier:failed",
      message: "Buddy: Verification failed.",
      tone: "warning",
    }
  }
  if (verdict === "pre_existing") {
    return {
      key: "verifier:pre_existing",
      message: "Buddy: Checks still have pre-existing failures.",
      tone: "warning",
    }
  }
  if (verdict === "unverified" || verdict === "unavailable") {
    return {
      key: "verifier:unavailable",
      message: "Buddy: Some checks could not finish.",
      tone: "warning",
    }
  }
  if (verdict === "flaky") {
    return {
      key: "verifier:flaky",
      message: "Buddy: A flaky check was detected.",
      tone: "warning",
    }
  }
  return null
}

export class BuddyNotifier {
  private readonly lastByKey = new Map<string, number>()
  private lastAt = Number.NEGATIVE_INFINITY

  constructor(private readonly now: () => number = Date.now) {}

  reset(): void {
    this.lastByKey.clear()
    this.lastAt = Number.NEGATIVE_INFINITY
  }

  consider(
    candidate: BuddyEventNotification | null,
    status: BuddyStatus,
    suppressed: boolean,
  ): BuddyEventNotification | null {
    if (!candidate) return null
    if (!status.enabled || !status.notifications || status.muted || suppressed) return null
    const now = this.now()
    const interval =
      BUDDY_NOTIFICATION_INTERVALS[status.notification_frequency] ??
      BUDDY_NOTIFICATION_INTERVALS.normal
    if (now - this.lastAt < interval) return null
    const previous = this.lastByKey.get(candidate.key)
    if (previous !== undefined && now - previous < BUDDY_NOTIFICATION_DEDUPE_MS) return null
    this.lastAt = now
    this.lastByKey.set(candidate.key, now)
    if (this.lastByKey.size > 64) {
      const oldest = this.lastByKey.keys().next().value
      if (oldest !== undefined) this.lastByKey.delete(oldest)
    }
    return candidate
  }
}

export function buddyHandoffBrief(question: string, reply: string): string {
  const cleanQuestion = clipBuddyText(question, 1_200)
  const cleanReply = clipBuddyText(reply, 2_400)
  const sections = [
    "Buddy suggestion for the main agent (read-only advice; verify before acting):",
    cleanQuestion ? `Question: ${cleanQuestion}` : "",
    cleanReply ? `Suggestion: ${cleanReply}` : "",
    "Inspect the workspace and apply changes only through the normal permission checks.",
  ].filter(Boolean)
  return clipBuddyText(sections.join("\n\n"), BUDDY_HANDOFF_LIMIT)
}

export type BuddyVisualState = "idle" | "thinking" | "success" | "caution" | "muted"

export type BuddyVisual = {
  state: BuddyVisualState
  symbol: string
  label: string
}

/** Static mascot states: one symbol and text label, never animated. */
export function buddyVisualState(input: {
  enabled: boolean
  muted: boolean
  submitting: boolean
  error: boolean
  turns: number
}): BuddyVisual {
  if (input.submitting) return { state: "thinking", symbol: "…", label: "thinking" }
  if (input.error) return { state: "caution", symbol: "!", label: "caution" }
  if (input.muted) return { state: "muted", symbol: "○", label: "muted" }
  if (input.enabled && input.turns > 0) return { state: "success", symbol: "✓", label: "success" }
  return { state: "idle", symbol: "○", label: "idle" }
}
