import { expect, test } from "bun:test"
import { testRender } from "@opentui/solid"
import {
  ApiError,
  type BuddyChatRequest,
  type BuddyChatResponse,
  type BuddyStatus,
  type EventEnvelope,
  type Meta,
  type Session,
} from "../src/api/client"
import {
  BUDDY_DISABLED_MESSAGE,
  BUDDY_HANDOFF_LIMIT,
  BUDDY_HISTORY_CHARS,
  BUDDY_MESSAGE_LIMIT,
  BUDDY_NOTIFICATION_DEDUPE_MS,
  BUDDY_NOTIFICATION_INTERVALS,
  BuddyNotifier,
  buddyErrorInfo,
  buddyEventNotification,
  buddyHandoffBrief,
  buddyStatusFromMeta,
  buildBuddyRequest,
  clipBuddyText,
  DEFAULT_BUDDY_STATUS,
  MAX_BUDDY_TURNS,
  normalizeBuddyStatus,
} from "../src/buddy"
import { commandCatalog, helpText, searchCommands } from "../src/commands"
import { TuiStore } from "../src/state"
import { resolveTheme } from "../src/theme"
import { App } from "../src/ui/App"
import { compactHornbill, hornbill, packRows } from "../src/ui/Logo"

type Internals = {
  api: Record<string, unknown>
  startStream: (id: string) => void
  handleEvent: (event: Partial<EventEnvelope>) => void
  beginSessionChange: (resetExpanded?: boolean) => number
}

const internals = (store: TuiStore) => store as unknown as Internals

const baseMeta: Meta = {
  name: "siwah",
  version: "0.1.0",
  protocol: "0.1",
  daemon_started_at: "2026-01-01T00:00:00Z",
  capabilities: {
    sse_resume: true,
    permission_modes: ["ask"],
    permission_profile: "default",
    features: ["buddy"],
  },
}

function session(id = "ses_buddy"): Session {
  return {
    id,
    cwd: "D:/fixture",
    title: "buddy fixture",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    metadata: {},
    last_event_seq: 0,
  }
}

function metaFor(buddy?: Partial<BuddyStatus> | null): Meta {
  if (!buddy) return baseMeta
  return { ...baseMeta, buddy: { ...DEFAULT_BUDDY_STATUS, ...buddy } }
}

function storeWith(
  options: {
    buddy?: Partial<BuddyStatus> | null
    theme?: "siwah-dark" | "mono" | "obsidian-dark"
    api?: Record<string, unknown>
    sessionId?: string | null
  } = {},
): TuiStore {
  const store = new TuiStore()
  store.theme(resolveTheme(options.theme ?? "siwah-dark", false))
  store.meta(metaFor(options.buddy))
  if (options.sessionId !== null) store.session(session(options.sessionId ?? "ses_buddy"))
  if (options.api) internals(store).api = options.api
  internals(store).startStream = () => {}
  return store
}

let eventSeq = 0
function emit(
  store: TuiStore,
  type: string,
  data: Record<string, unknown>,
  sessionId = "ses_buddy",
): void {
  eventSeq += 1
  internals(store).handleEvent({
    type,
    data,
    seq: eventSeq,
    id: `buddy-event-${eventSeq}`,
    session_id: sessionId,
  })
}

async function settle(ui: Awaited<ReturnType<typeof testRender>>) {
  for (let index = 0; index < 4; index += 1) {
    await Promise.resolve()
    await ui.renderOnce()
  }
}

function buddyToasts(store: TuiStore) {
  return store.toasts().filter((toast) => toast.text.startsWith("Buddy:"))
}

function spriteCells(pixels: readonly string[]): number {
  return packRows(pixels).reduce(
    (total, row) => total + row.filter(({ top, bottom }) => top !== "." || bottom !== ".").length,
    0,
  )
}

function blockCount(frame: string): number {
  return (frame.match(/[▀▄█]/g) ?? []).length
}

const okReply: BuddyChatResponse = {
  reply: "Split parsing from IO.",
  provider: "mock",
  model: "model-a",
  read_only: true,
  handoff_available: true,
}

test("buddy status defaults to disabled and normalizes unsafe or unknown settings", () => {
  expect(DEFAULT_BUDDY_STATUS).toEqual({
    enabled: false,
    visible: true,
    notifications: false,
    muted: false,
    notification_frequency: "normal",
    style: "minimal",
    read_only: true,
  })
  expect(buddyStatusFromMeta(null)).toEqual(DEFAULT_BUDDY_STATUS)
  expect(buddyStatusFromMeta(baseMeta)).toEqual(DEFAULT_BUDDY_STATUS)
  expect(
    normalizeBuddyStatus({
      enabled: true,
      visible: false,
      notifications: true,
      muted: true,
      notification_frequency: "extreme" as never,
      style: "animated" as never,
      read_only: false,
    }),
  ).toEqual({
    enabled: true,
    visible: false,
    notifications: true,
    muted: true,
    notification_frequency: "normal",
    style: "minimal",
    read_only: true,
  })
  expect(
    normalizeBuddyStatus({ style: "sprite", notification_frequency: "high", read_only: false }),
  ).toMatchObject({ style: "sprite", notification_frequency: "high", read_only: true })
})

test("buddy requests are bounded, sanitized, and keep only recent history", () => {
  expect(buildBuddyRequest("   ")).toBeNull()
  expect(buildBuddyRequest("\x1b[31m\x1b[0m")).toBeNull()
  expect(clipBuddyText("abcdefghij", 6)).toBe("abcdef")
  const truncated = clipBuddyText("abcdefghijklmnopqrstuvwxyz", 20)
  expect(truncated).toBe("abcdef...[truncated]")
  expect(truncated.length).toBeLessThanOrEqual(20)

  const turns = Array.from({ length: 10 }, (_, index) => ({
    question: `question ${index} ${"x".repeat(5_000)}`,
    reply: `reply ${index} ${"y".repeat(5_000)}`,
    provider: "mock",
    model: "model-a",
    readOnly: true,
    handoffAvailable: true,
  }))
  const request = buildBuddyRequest("  Explain \x1b[31mthis  ", {
    selectedContext: "context ".repeat(2_000),
    turns,
  })
  expect(request).not.toBeNull()
  expect(request?.message).toBe("Explain this")
  expect(request?.message.length).toBeLessThanOrEqual(BUDDY_MESSAGE_LIMIT)
  expect(request?.selected_context?.length ?? 0).toBeLessThanOrEqual(8_000)
  expect(request?.selected_context?.endsWith("...[truncated]")).toBe(true)
  expect(request?.history?.length).toBe(12)
  expect(request?.history?.every((item) => item.content.length <= BUDDY_HISTORY_CHARS)).toBe(true)
  expect(request?.history?.at(-1)).toMatchObject({
    role: "assistant",
    content: expect.stringContaining("reply 9"),
  })
  expect(Object.keys(request ?? {}).sort()).toEqual(["history", "message", "selected_context"])

  const clean = buildBuddyRequest("Check \x1b[31mthis", { selectedContext: "  \x1b[0m " })
  expect(clean).toEqual({ message: "Check this" })
  const long = buildBuddyRequest("q".repeat(9_000))
  expect(long?.message.length).toBeLessThanOrEqual(BUDDY_MESSAGE_LIMIT)
  expect(long?.message.endsWith("...[truncated]")).toBe(true)
})

test("buddy handoff brief is bounded, sanitized, and uses normal permission flow", () => {
  const brief = buddyHandoffBrief(" Why? \x1b[31m", "Do \x1b[32mthis ".repeat(1_000))
  expect(brief).toContain("Buddy suggestion for the main agent")
  expect(brief).toContain("Question: Why?")
  expect(brief).toContain("Suggestion: Do this")
  expect(brief).toContain("normal permission checks")
  expect(brief.length).toBeLessThanOrEqual(BUDDY_HANDOFF_LIMIT)
  expect(brief).not.toContain("\x1b")
  expect(brief).not.toContain("[31m")
})

test("buddy event notifications are deterministic, payload-free, and deduplicated", () => {
  expect(
    buddyEventNotification("task.completed", { id: "t1", title: "SECRET", output: "token" }),
  ).toEqual({
    key: "task.completed:t1",
    message: "Buddy: A background task completed.",
    tone: "info",
  })
  expect(buddyEventNotification("task.failed", { id: "t1" })).toEqual({
    key: "task.failed:t1",
    message: "Buddy: A background task failed.",
    tone: "warning",
  })
  expect(
    buddyEventNotification("permission.request", { request_id: "p1", preview: "SECRET" }),
  ).toEqual({
    key: "permission.request:p1",
    message: "Buddy: A permission request is waiting.",
    tone: "warning",
  })
  expect(buddyEventNotification("verifier", { status: "baseline", verdict: "passed" })).toBeNull()
  expect(buddyEventNotification("verifier", { status: "running" })).toBeNull()
  expect(buddyEventNotification("verifier", { status: "retry" })).toBeNull()
  expect(buddyEventNotification("verifier", { status: "passed", verdict: "passed" })).toEqual({
    key: "verifier:passed",
    message: "Buddy: Verification passed.",
    tone: "success",
  })
  expect(buddyEventNotification("verifier", { status: "failed", verdict: "failed" })).toEqual({
    key: "verifier:failed",
    message: "Buddy: Verification failed.",
    tone: "warning",
  })
  expect(buddyEventNotification("verifier", { status: "failed" })).toEqual({
    key: "verifier:failed",
    message: "Buddy: Verification failed.",
    tone: "warning",
  })
  expect(buddyEventNotification("verifier", { status: "done", verdict: "pre_existing" })).toEqual({
    key: "verifier:pre_existing",
    message: "Buddy: Checks still have pre-existing failures.",
    tone: "warning",
  })
  expect(buddyEventNotification("verifier", { status: "done", verdict: "unverified" })).toEqual({
    key: "verifier:unavailable",
    message: "Buddy: Some checks could not finish.",
    tone: "warning",
  })
  expect(buddyEventNotification("verifier", { status: "done", verdict: "unavailable" })).toEqual({
    key: "verifier:unavailable",
    message: "Buddy: Some checks could not finish.",
    tone: "warning",
  })
  expect(buddyEventNotification("verifier", { status: "done", verdict: "flaky" })).toEqual({
    key: "verifier:flaky",
    message: "Buddy: A flaky check was detected.",
    tone: "warning",
  })
  expect(buddyEventNotification("message.delta", { delta: "SECRET" })).toBeNull()
  for (const type of ["task.completed", "task.failed", "permission.request"]) {
    const candidate = buddyEventNotification(type, { id: "x", title: "SECRET", output: "SECRET" })
    expect(candidate?.message ?? "").not.toContain("SECRET")
  }

  let now = 1_000_000
  const notifier = new BuddyNotifier(() => now)
  const status = normalizeBuddyStatus({ enabled: true, notifications: true })
  const candidate = {
    key: "task.completed:t1",
    message: "Buddy: A background task completed.",
    tone: "info" as const,
  }
  expect(notifier.consider(candidate, status, true)).toBeNull()
  expect(
    notifier.consider(candidate, normalizeBuddyStatus({ notifications: true }), false),
  ).toBeNull()
  expect(
    notifier.consider(
      candidate,
      normalizeBuddyStatus({ enabled: true, notifications: true, muted: true }),
      false,
    ),
  ).toBeNull()
  expect(notifier.consider(candidate, normalizeBuddyStatus({ enabled: true }), false)).toBeNull()
  expect(notifier.consider(candidate, status, false)).toEqual(candidate)

  now += BUDDY_NOTIFICATION_INTERVALS.normal - 1
  expect(notifier.consider({ ...candidate, key: "task.failed:t2" }, status, false)).toBeNull()
  now += 1
  expect(notifier.consider(candidate, status, false)).toBeNull()
  expect(notifier.consider({ ...candidate, key: "task.failed:t2" }, status, false)).not.toBeNull()

  const high = normalizeBuddyStatus({
    enabled: true,
    notifications: true,
    notification_frequency: "high",
  })
  now += BUDDY_NOTIFICATION_INTERVALS.high - 1
  expect(notifier.consider({ ...candidate, key: "task.completed:t3" }, high, false)).toBeNull()
  now += 1
  expect(notifier.consider({ ...candidate, key: "task.completed:t3" }, high, false)).not.toBeNull()

  const low = normalizeBuddyStatus({
    enabled: true,
    notifications: true,
    notification_frequency: "low",
  })
  now += BUDDY_NOTIFICATION_INTERVALS.low - 1
  expect(notifier.consider({ ...candidate, key: "permission.request:p1" }, low, false)).toBeNull()
  now += 1
  expect(
    notifier.consider({ ...candidate, key: "permission.request:p1" }, low, false),
  ).not.toBeNull()
  now += 1
  expect(notifier.consider(candidate, low, false)).toBeNull()

  notifier.reset()
  now += BUDDY_NOTIFICATION_DEDUPE_MS
  expect(notifier.consider(candidate, status, false)).toEqual(candidate)
})

test("buddy errors map to stable codes with retryability and sanitized messages", () => {
  expect(buddyErrorInfo(new ApiError("Buddy is disabled", 409, "buddy_disabled"))).toEqual({
    code: "buddy_disabled",
    message: "Buddy is disabled",
    retryable: false,
  })
  expect(
    buddyErrorInfo(
      new ApiError("overloaded \x1b[31mrequest", 502, "buddy_provider_error", {
        retryable: true,
      }),
    ),
  ).toEqual({
    code: "buddy_provider_error",
    message: "overloaded request",
    retryable: true,
  })
  expect(
    buddyErrorInfo(new ApiError("", 502, "buddy_provider_error", { retryable: false })),
  ).toEqual({
    code: "buddy_provider_error",
    message: "Buddy provider request failed.",
    retryable: false,
  })
  expect(buddyErrorInfo(new ApiError("busy", 409, "buddy_unavailable"))).toEqual({
    code: "buddy_unavailable",
    message: "busy",
    retryable: false,
  })
  expect(buddyErrorInfo(new ApiError("gone", 404, "session_not_found"))).toEqual({
    code: "session_not_found",
    message: "This session no longer exists.",
    retryable: false,
  })
  expect(buddyErrorInfo(new ApiError("down", 503, "runtime_unavailable"))).toEqual({
    code: "runtime_unavailable",
    message: "Daemon unavailable. Start `siwah serve` and retry.",
    retryable: false,
  })
  expect(buddyErrorInfo(new ApiError("bad", 401, "unauthorized"))).toEqual({
    code: "unauthorized",
    message: "The local daemon token is invalid. Restart `siwah serve`.",
    retryable: false,
  })
  expect(buddyErrorInfo(new ApiError("weird \x1b[31m", 500, "other"))).toEqual({
    code: "other",
    message: "weird",
    retryable: false,
  })
  expect(buddyErrorInfo(new Error("fetch failed"))).toEqual({
    code: "buddy_transport_error",
    message: "Could not reach the daemon. Start `siwah serve` and retry.",
    retryable: true,
  })
  expect(buddyErrorInfo(new Error("boom"))).toEqual({
    code: "buddy_error",
    message: "boom",
    retryable: false,
  })
})

test("buddy command appears in the searchable catalog and help", () => {
  expect(commandCatalog().some((command) => command.name === "/buddy")).toBe(true)
  expect(searchCommands("buddy")[0]?.name).toBe("/buddy")
  expect(helpText).toContain("/buddy")
})

test("disabled buddy performs no model calls and emits no notifications", async () => {
  const requests: BuddyChatRequest[] = []
  const store = storeWith({
    buddy: { enabled: false, notifications: true },
    api: {
      buddyChat: async (_sessionId: string, body: BuddyChatRequest) => {
        requests.push(body)
        return okReply
      },
    },
  })
  expect(store.buddyStatus()).toEqual({ ...DEFAULT_BUDDY_STATUS, notifications: true })
  expect(await store.askBuddy("Should I refactor?")).toBe(false)
  expect(requests).toEqual([])
  expect(store.buddyTurns()).toEqual([])
  expect(store.buddyError()).toEqual({
    code: "buddy_disabled",
    message: BUDDY_DISABLED_MESSAGE,
    retryable: false,
  })
  expect(store.messages()).toEqual([])
  emit(store, "task.completed", { id: "task_1", title: "SECRET", output: "token" })
  emit(store, "verifier", { status: "failed", verdict: "failed" })
  expect(buddyToasts(store)).toEqual([])
  expect(requests).toEqual([])
})

test("askBuddy sends bounded history and never mutates sessions or transcripts", async () => {
  const requests: BuddyChatRequest[] = []
  const store = storeWith({
    buddy: { enabled: true },
    api: {
      buddyChat: async (sessionId: string, body: BuddyChatRequest) => {
        expect(sessionId).toBe("ses_buddy")
        requests.push(body)
        return { ...okReply, reply: `reply ${requests.length}` }
      },
    },
  })
  expect(
    await store.askBuddy("  How do I split this file? \x1b[31m", "  selected file context  "),
  ).toBe(true)
  expect(requests[0]).toEqual({
    message: "How do I split this file?",
    selected_context: "selected file context",
  })
  expect(store.buddyTurns()).toHaveLength(1)
  expect(store.buddyTurns()[0]).toMatchObject({
    question: "How do I split this file?",
    reply: "reply 1",
    provider: "mock",
    model: "model-a",
    readOnly: true,
    handoffAvailable: true,
  })
  expect(await store.askBuddy("And the tests?")).toBe(true)
  expect(requests[1]).toEqual({
    message: "And the tests?",
    history: [
      { role: "user", content: "How do I split this file?" },
      { role: "assistant", content: "reply 1" },
    ],
  })
  expect(store.session()).toEqual(session())
  expect(store.messages()).toEqual([])
  expect(store.tasks()).toEqual([])
  expect(store.running()).toBe(false)
  expect(store.promptText()).toBe("")
  expect(requests).toHaveLength(2)

  for (let index = 0; index < MAX_BUDDY_TURNS; index += 1) {
    expect(await store.askBuddy(`follow-up ${index}`)).toBe(true)
  }
  expect(store.buddyTurns()).toHaveLength(MAX_BUDDY_TURNS)
  expect(store.buddyTurns().at(-1)?.question).toBe(`follow-up ${MAX_BUDDY_TURNS - 1}`)
  expect(requests.at(-1)?.history).toHaveLength(12)
  expect(requests.at(-1)?.history?.[0]?.content).toBe("And the tests?")
})

test("askBuddy maps provider failures and keeps prior turns", async () => {
  let fail = false
  const store = storeWith({
    buddy: { enabled: true },
    api: {
      buddyChat: async () => {
        if (fail) {
          throw new ApiError("provider busy", 502, "buddy_provider_error", { retryable: true })
        }
        return okReply
      },
    },
  })
  expect(await store.askBuddy("First")).toBe(true)
  fail = true
  expect(await store.askBuddy("Second")).toBe(false)
  expect(store.buddyError()).toEqual({
    code: "buddy_provider_error",
    message: "provider busy",
    retryable: true,
  })
  expect(store.buddySubmitting()).toBe(false)
  expect(store.buddyTurns()).toHaveLength(1)
  expect(store.buddyTurns()[0]?.question).toBe("First")

  fail = false
  expect(await store.askBuddy("Second")).toBe(true)
  expect(store.buddyError()).toBeNull()
  expect(store.buddyTurns()).toHaveLength(2)
})

test("snapshot boundaries clear buddy state on session change", async () => {
  const store = storeWith({
    buddy: { enabled: true },
    api: { buddyChat: async () => okReply },
  })
  expect(await store.askBuddy("First")).toBe(true)
  expect(store.buddyTurns()).toHaveLength(1)
  internals(store).beginSessionChange()
  expect(store.buddyTurns()).toEqual([])
  expect(store.buddySubmitting()).toBe(false)
  expect(store.buddyError()).toBeNull()
})

test("buddy notifications respect active input, gating, rate limits, and payload privacy", () => {
  const store = storeWith({
    buddy: { enabled: true, notifications: true, notification_frequency: "high" },
  })
  emit(store, "verifier", { status: "baseline", verdict: "passed" })
  expect(buddyToasts(store)).toHaveLength(0)

  store.promptText("typing")
  emit(store, "task.completed", {
    id: "task_secret",
    title: "SECRET_TITLE",
    output: "sk-secret-token",
  })
  expect(buddyToasts(store)).toHaveLength(0)

  store.promptText("")
  emit(store, "task.completed", {
    id: "task_secret",
    title: "SECRET_TITLE",
    output: "sk-secret-token",
  })
  expect(buddyToasts(store).map((toast) => toast.text)).toEqual([
    "Buddy: A background task completed.",
  ])
  expect(JSON.stringify(store.toasts())).not.toContain("SECRET_TITLE")
  expect(JSON.stringify(store.toasts())).not.toContain("sk-secret-token")

  emit(store, "task.failed", { id: "task_secret" })
  expect(buddyToasts(store)).toHaveLength(1)

  const dialogStore = storeWith({
    buddy: { enabled: true, notifications: true, notification_frequency: "high" },
  })
  dialogStore.openDialog({ type: "buddy" })
  emit(dialogStore, "task.completed", { id: "task_dialog" })
  expect(buddyToasts(dialogStore)).toHaveLength(0)

  const mutedStore = storeWith({
    buddy: { enabled: true, notifications: true, muted: true, notification_frequency: "high" },
  })
  emit(mutedStore, "task.completed", { id: "task_muted" })
  expect(buddyToasts(mutedStore)).toHaveLength(0)

  const offStore = storeWith({
    buddy: { enabled: true, notifications: false, notification_frequency: "high" },
  })
  emit(offStore, "task.completed", { id: "task_off" })
  expect(buddyToasts(offStore)).toHaveLength(0)
})

test("disabled buddy adds no welcome presence and /buddy explains how to enable it", async () => {
  const requests: BuddyChatRequest[] = []
  const store = storeWith({
    api: {
      buddyChat: async (_sessionId: string, body: BuddyChatRequest) => {
        requests.push(body)
        return okReply
      },
    },
  })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    const welcome = ui.captureCharFrame()
    expect(welcome).toContain("siwah")
    expect(welcome).not.toContain("/buddy")
    expect(welcome).not.toContain("read-only companion")

    ui.mockInput.typeText("/buddy")
    ui.mockInput.pressEnter()
    await ui.renderOnce()
    expect(store.dialog()?.type).toBe("buddy")
    const frame = ui.captureCharFrame()
    expect(frame).toContain("buddy · read-only companion")
    expect(frame).toContain("Buddy is disabled")
    expect(frame).toContain("[buddy] enabled = true")
    expect(frame).not.toContain("Ask Buddy for a read-only second opinion")
    ui.mockInput.pressEscape()
    await Bun.sleep(20)
    await ui.renderOnce()
    expect(store.dialog()).toBeNull()
    expect(requests).toEqual([])
  } finally {
    await ui.dispose()
  }
})

test("enabled buddy dialog renders read-only turns and sends only on explicit submit", async () => {
  const requests: BuddyChatRequest[] = []
  const pending = Promise.withResolvers<BuddyChatResponse>()
  const store = storeWith({
    buddy: { enabled: true, style: "sprite" },
    api: {
      buddyChat: async (_sessionId: string, body: BuddyChatRequest) => {
        requests.push(body)
        return pending.promise
      },
    },
  })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.renderOnce()
    const welcome = ui.captureCharFrame()
    expect(welcome).toContain("/buddy")
    expect(welcome).toContain("read-only companion")
    expect(requests).toEqual([])

    ui.mockInput.typeText("/buddy")
    ui.mockInput.pressEnter()
    await ui.renderOnce()
    expect(store.dialog()?.type).toBe("buddy")
    expect(requests).toEqual([])
    const opened = ui.captureCharFrame()
    expect(opened).toContain("A calm coding companion")
    expect(opened).toContain("read-only · no file edits or tool calls")
    expect(opened).toContain("Ask Buddy for a read-only second opinion")
    expect(blockCount(opened)).toBeGreaterThan(0)

    await ui.mockInput.typeText("How should I split this module?")
    ui.mockInput.pressEnter()
    await ui.renderOnce()
    expect(requests).toEqual([{ message: "How should I split this module?" }])
    expect(store.buddySubmitting()).toBe(true)
    expect(ui.captureCharFrame()).toContain("Buddy is thinking (read-only)…")

    pending.resolve(okReply)
    await settle(ui)
    expect(store.buddySubmitting()).toBe(false)
    const answered = ui.captureCharFrame()
    expect(answered).toContain("How should I split this module?")
    expect(answered).toContain("buddy · mock/model-a · read-only")
    expect(answered).toContain("Split parsing from IO.")
    expect(store.messages()).toEqual([])
    expect(requests).toHaveLength(1)
    const input = ui.renderer.root.findDescendantById("buddy-input") as
      | { value?: string }
      | undefined
    expect(input?.value ?? "").toBe("")
    await ui.mockInput.typeText("Next question?")
    await ui.renderOnce()
    expect(requests).toHaveLength(1)
  } finally {
    await ui.dispose()
  }
})

test("buddy errors are sanitized and keep the question for retry", async () => {
  const requests: BuddyChatRequest[] = []
  let fail = true
  const store = storeWith({
    buddy: { enabled: true },
    api: {
      buddyChat: async (_sessionId: string, body: BuddyChatRequest) => {
        requests.push(body)
        if (fail) {
          throw new ApiError("provider rejected \x1b[31mrequest", 502, "buddy_provider_error", {
            retryable: true,
          })
        }
        return okReply
      },
    },
  })
  store.openDialog({ type: "buddy" })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(ui)
    await ui.mockInput.typeText("Is this safe?")
    ui.mockInput.pressEnter()
    await settle(ui)
    expect(requests).toEqual([{ message: "Is this safe?" }])
    const failed = ui.captureCharFrame()
    expect(failed).toContain("provider rejected request")
    expect(failed).not.toContain("\x1b")
    expect(failed).not.toContain("[31m")
    expect(failed).toContain("Press Enter to retry; your question is kept.")
    expect(store.buddyError()).toMatchObject({ code: "buddy_provider_error", retryable: true })
    const input = ui.renderer.root.findDescendantById("buddy-input") as
      | { value?: string }
      | undefined
    expect(input?.value).toBe("Is this safe?")
    expect(store.buddyTurns()).toEqual([])

    fail = false
    ui.mockInput.pressEnter()
    await settle(ui)
    expect(requests).toHaveLength(2)
    expect(requests[1]).toEqual({ message: "Is this safe?" })
    expect(ui.captureCharFrame()).toContain("Split parsing from IO.")
    expect(store.buddyError()).toBeNull()
    expect(store.buddyTurns()).toHaveLength(1)
  } finally {
    await ui.dispose()
  }
})

test("buddy handoff adds advice to the composer draft without sending", async () => {
  const requests: BuddyChatRequest[] = []
  let sends = 0
  const store = storeWith({
    buddy: { enabled: true },
    api: {
      buddyChat: async (_sessionId: string, body: BuddyChatRequest) => {
        requests.push(body)
        return okReply
      },
    },
  })
  store.sendPrompt = (async () => {
    sends += 1
    return true
  }) as typeof store.sendPrompt

  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await ui.mockInput.typeText("Keep this draft")
    await ui.renderOnce()
    expect(store.promptText()).toBe("Keep this draft")
    store.openDialog({ type: "buddy" })
    await settle(ui)
    await ui.mockInput.typeText("How should I refactor?")
    ui.mockInput.pressEnter()
    await settle(ui)
    const frame = ui.captureCharFrame()
    expect(frame).toContain("Hand off to main agent")
    expect(frame).toContain("Alt+H hand off")

    ui.mockInput.pressKey("h", { meta: true })
    await settle(ui)
    expect(store.dialog()).toBeNull()
    expect(store.promptText()).toContain("Keep this draft\n\nBuddy suggestion for the main agent")
    expect(store.promptText()).toContain("Question: How should I refactor?")
    expect(store.promptText()).toContain("Suggestion: Split parsing from IO.")
    expect(store.promptText()).toContain("normal permission checks")
    expect(sends).toBe(0)
    expect(requests).toHaveLength(1)
    expect(store.toasts().some((toast) => toast.text.includes("review and send"))).toBe(true)

    await ui.mockInput.typeText("!")
    await ui.renderOnce()
    expect(store.promptText().endsWith("!")).toBe(true)
    expect(sends).toBe(0)
  } finally {
    await ui.dispose()
  }
})

test("buddy handoff click and unavailable handoff behave safely", async () => {
  const store = storeWith({
    buddy: { enabled: true },
    api: {
      buddyChat: async () => ({ ...okReply, handoff_available: true }),
    },
  })
  const ui = await testRender(() => <App store={store} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    store.openDialog({ type: "buddy" })
    await settle(ui)
    await ui.mockInput.typeText("Should I inline this?")
    ui.mockInput.pressEnter()
    await settle(ui)
    const lines = ui.captureCharFrame().split("\n")
    const row = lines.findIndex((line) => line.includes("Hand off to main agent"))
    expect(row).toBeGreaterThanOrEqual(0)
    const column = (lines[row]?.indexOf("Hand off to main agent") ?? 0) + 1
    await ui.mockMouse.click(column, row)
    await settle(ui)
    expect(store.dialog()).toBeNull()
    expect(store.promptText()).toContain("Question: Should I inline this?")
  } finally {
    await ui.dispose()
  }

  const unavailable = storeWith({
    buddy: { enabled: true },
    api: {
      buddyChat: async () => ({
        ...okReply,
        reply: "No handoff available.",
        handoff_available: false,
      }),
    },
  })
  unavailable.promptText("original draft")
  unavailable.openDialog({ type: "buddy" })
  const second = await testRender(() => <App store={unavailable} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(second)
    await second.mockInput.typeText("Can I hand this off?")
    second.mockInput.pressEnter()
    await settle(second)
    const frame = second.captureCharFrame()
    expect(frame).toContain("No handoff available.")
    expect(frame).not.toContain("Hand off to main agent")
    expect(frame).not.toContain("Alt+H hand off")
    second.mockInput.pressKey("h", { meta: true })
    await settle(second)
    expect(unavailable.dialog()?.type).toBe("buddy")
    expect(unavailable.promptText()).toBe("original draft")
  } finally {
    await second.dispose()
  }
})

test("buddy sprite stays static across color, monochrome, narrow, and resized terminals", async () => {
  const previousNoColor = process.env.NO_COLOR
  const fullBlocks = spriteCells(hornbill)
  const compactBlocks = spriteCells(compactHornbill)
  expect(fullBlocks).toBeGreaterThan(compactBlocks)

  const spriteStore = storeWith({ buddy: { enabled: true, style: "sprite" } })
  spriteStore.openDialog({ type: "buddy" })
  const ui = await testRender(() => <App store={spriteStore} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(ui)
    const wide = ui.captureCharFrame()
    expect(wide).toContain("Buddy")
    expect(blockCount(wide)).toBeGreaterThanOrEqual(fullBlocks)
    await ui.resize(40, 20)
    await ui.renderOnce()
    const compact = ui.captureCharFrame()
    expect(blockCount(compact)).toBeGreaterThanOrEqual(compactBlocks)
    expect(blockCount(compact)).toBeLessThan(fullBlocks)
    await ui.resize(20, 20)
    await ui.renderOnce()
    const narrow = ui.captureCharFrame()
    expect(narrow).toContain("buddy")
    expect(blockCount(narrow)).toBe(0)
  } finally {
    await ui.dispose()
  }

  const minimalStore = storeWith({ buddy: { enabled: true, style: "minimal" } })
  minimalStore.openDialog({ type: "buddy" })
  const minimalUi = await testRender(() => <App store={minimalStore} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(minimalUi)
    const minimal = minimalUi.captureCharFrame()
    expect(blockCount(minimal)).toBeGreaterThanOrEqual(compactBlocks)
    expect(blockCount(minimal)).toBeLessThan(fullBlocks)
    expect(minimal).toContain("buddy · read-only companion")
  } finally {
    await minimalUi.dispose()
  }

  const monoStore = storeWith({ buddy: { enabled: true, style: "sprite" }, theme: "mono" })
  monoStore.openDialog({ type: "buddy" })
  const monoUi = await testRender(() => <App store={monoStore} initialize={false} />, {
    width: 100,
    height: 32,
  })
  try {
    await settle(monoUi)
    expect(blockCount(monoUi.captureCharFrame())).toBeGreaterThanOrEqual(compactBlocks)
  } finally {
    await monoUi.dispose()
  }

  process.env.NO_COLOR = "1"
  try {
    const noColorStore = storeWith({ buddy: { enabled: true, style: "sprite" } })
    noColorStore.openDialog({ type: "buddy" })
    const noColorUi = await testRender(() => <App store={noColorStore} initialize={false} />, {
      width: 100,
      height: 32,
    })
    try {
      await settle(noColorUi)
      expect(blockCount(noColorUi.captureCharFrame())).toBeGreaterThanOrEqual(compactBlocks)
    } finally {
      await noColorUi.dispose()
    }
  } finally {
    if (previousNoColor === undefined) delete process.env.NO_COLOR
    else process.env.NO_COLOR = previousNoColor
  }
})

test("buddy welcome presence is gated by enabled, visible, room, and daemon health", async () => {
  const cases: Array<{ store: TuiStore; width: number; height: number; visible: boolean }> = []
  const hiddenVisible = storeWith({ buddy: { enabled: true, visible: false } })
  cases.push({ store: hiddenVisible, width: 100, height: 32, visible: false })
  const narrowRoom = storeWith({ buddy: { enabled: true, visible: true } })
  cases.push({ store: narrowRoom, width: 40, height: 20, visible: false })
  const shortRoom = storeWith({ buddy: { enabled: true, visible: true } })
  cases.push({ store: shortRoom, width: 100, height: 20, visible: false })
  const broken = storeWith({ buddy: { enabled: true, visible: true } })
  broken.runtimeError("daemon offline")
  cases.push({ store: broken, width: 100, height: 32, visible: false })
  const shown = storeWith({ buddy: { enabled: true, visible: true } })
  cases.push({ store: shown, width: 100, height: 32, visible: true })

  for (const item of cases) {
    const ui = await testRender(() => <App store={item.store} initialize={false} />, {
      width: item.width,
      height: item.height,
    })
    try {
      await ui.renderOnce()
      const frame = ui.captureCharFrame()
      expect(frame.includes("read-only companion")).toBe(item.visible)
      expect(frame.includes("/buddy")).toBe(item.visible)
    } finally {
      await ui.dispose()
    }
  }
})
