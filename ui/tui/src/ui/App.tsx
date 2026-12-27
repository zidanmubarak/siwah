import { type BoxRenderable, MacOSScrollAccel, type ScrollBoxRenderable } from "@opentui/core"
import { useKeyboard, useRenderer, useTerminalDimensions } from "@opentui/solid"
import { createEffect, createMemo, createSignal, Index, onCleanup, onMount, Show } from "solid-js"
import { backgroundWorkSummary } from "../backgroundActivity"
import { bindingMatches, filterCommands, filterFiles } from "../commands"
import { loadTuiConfig, type TuiLayout } from "../config"
import { initPrompt, learnPrompt, reviewPrompt } from "../prompts"
import type { PromptImage, TuiStore } from "../state"
import type { Theme } from "../theme"
import { clipCells, copyText, isQuickNote } from "../util"
import { ActivityBar } from "./ActivityBar"
import { BackgroundCompletions } from "./BackgroundCompletions"
import {
  DimensionsContext,
  LayoutContext,
  StoreContext,
  setActiveStore,
  setActiveTheme,
  ThemeContext,
  useDimensions,
  useStore,
  useTheme,
  useTokens,
} from "./context"
import { DialogHost } from "./Dialogs"
import { InlineHost } from "./InlineHost"
import { MessageView } from "./MessageView"
import { NextFooter } from "./NextFooter"
import { PermissionDialog } from "./PermissionDialog"
import type { PromptHandle } from "./PromptBox"
import { PromptBox } from "./PromptBox"
import { PulseFooter } from "./PulseFooter"
import { QuestionPanel } from "./QuestionPanel"
import { RunNotice } from "./RunNotice"
import { StatusBar } from "./StatusBar"
import { createSerialPoller } from "./serialPoller"
import { nextContentInset, nextShellWidth } from "./shellLayout"
import { ToastStack } from "./ToastStack"
import { TodoPanel } from "./TodoPanel"
import { UpdateNotice, Welcome } from "./Welcome"
import { welcomeGeometry } from "./welcomeLayout"

class TranscriptScrollAcceleration extends MacOSScrollAccel {
  override tick(now?: number): number {
    return Math.max(2, super.tick(now))
  }
}

export function App(props: { store: TuiStore; initialize?: boolean; layout?: TuiLayout }) {
  const renderer = useRenderer()
  const dimensions = useTerminalDimensions()
  renderer.setMaxListeners(100)
  // Components retain this object; each property reads the current theme.
  // Theme changes must not remount the composer and lose its draft.
  const theme = new Proxy({} as Theme, {
    get: (_target, key) => Reflect.get(props.store.theme(), key),
  })
  onMount(() => {
    if (props.initialize !== false) void props.store.initialize()
  })
  setActiveStore(props.store)
  setActiveTheme(theme)
  return (
    <StoreContext.Provider value={props.store}>
      <ThemeContext.Provider value={theme}>
        <DimensionsContext.Provider value={dimensions}>
          <LayoutContext.Provider value={props.layout ?? "classic"}>
            <Shell layout={props.layout ?? "classic"} />
          </LayoutContext.Provider>
        </DimensionsContext.Provider>
      </ThemeContext.Provider>
    </StoreContext.Provider>
  )
}

function Shell(props: { layout: TuiLayout }) {
  const store = useStore()
  const renderer = useRenderer()
  const theme = useTheme()
  const tokens = useTokens()
  const keybinds = loadTuiConfig().keybinds
  const dimensions = useDimensions()
  const next = () => props.layout === "next"
  const promptText = () => store.promptText()
  const [inlineSelected, setInlineSelected] = createSignal(0)
  const [inlineDismissed, setInlineDismissed] = createSignal<string | null>(null)
  const [promptFocused, setPromptFocused] = createSignal(false)
  let welcomeShown = false
  const renderWelcome = () => {
    const animated = !welcomeShown
    welcomeShown = true
    return <Welcome animated={animated} zen={zen()} next={next()} />
  }
  let promptHandle: PromptHandle | undefined
  let lastEscape = 0

  const mention = createMemo(() => {
    const text = promptText()
    // A direct shell command may contain a literal @ argument, not a file mention.
    if (text.trimStart().startsWith("!")) return null
    const match = /(?:^|\s)@([^\s]*)$/.exec(text)
    if (!match) return null
    const at = text.lastIndexOf("@")
    return { at, query: match[1] ?? "" }
  })
  const slash = createMemo(() => {
    const text = promptText()
    if (!text.startsWith("/") || text.includes("\n") || /\s/.test(text.slice(1))) return null
    return text
  })
  const inlineKind = () => {
    const kind = mention() ? "files" : slash() ? "commands" : null
    if (!kind || inlineDismissed() === promptText()) return null
    return kind
  }
  createEffect(() => {
    promptText()
    setInlineDismissed(null)
  })
  const inlineItems = createMemo(() => {
    if (mention()) {
      return filterFiles(mention()?.query ?? "", store.files()).map((file) => ({
        label: file,
        detail: "file",
        value: file,
      }))
    }
    if (slash()) {
      const custom = store.customCommands().map((command) => ({
        name: `/${command.name}`,
        description: command.description,
      }))
      return filterCommands(slash() ?? "", custom).map((command) => ({
        label: command.name,
        detail: command.description,
        value: command.name,
      }))
    }
    return []
  })

  // Keep the highlighted completion and the Enter action in sync after async file reloads.
  createEffect(() => {
    const last = Math.max(0, inlineItems().length - 1)
    setInlineSelected((index) => Math.min(index, last))
  })

  createEffect(() => {
    if (mention()) void store.loadFiles()
  })

  const inputBlocked = createMemo(() =>
    Boolean(store.permission() || store.question() || store.dialog()),
  )
  createEffect(() => {
    const modal = inputBlocked()
    let cancelled = false
    onCleanup(() => {
      cancelled = true
    })
    queueMicrotask(() => {
      if (cancelled || !promptHandle || inputBlocked() !== modal) return
      if (modal) promptHandle.blur()
      else promptHandle.focus()
    })
  })

  let transcript: ScrollBoxRenderable | undefined
  const scrollAcceleration = new TranscriptScrollAcceleration()
  const [awayFromLatest, setAwayFromLatest] = createSignal(false)
  const [scrollPosition, setScrollPosition] = createSignal(100)
  const TRANSCRIPT_WINDOW = 180
  const [renderLimit, setRenderLimit] = createSignal(TRANSCRIPT_WINDOW)
  let windowSessionId: string | null = null
  createEffect(() => {
    const id = store.session()?.id ?? null
    if (id === windowSessionId) return
    windowSessionId = id
    setRenderLimit(TRANSCRIPT_WINDOW)
  })
  const trackScroll = (node: ScrollBoxRenderable) => {
    transcript = node
    const update = () => {
      if (node.isDestroyed) return
      const max = Math.max(1, node.scrollHeight - node.verticalScrollBar.viewportSize)
      const away = node.scrollTop < max - 1
      setAwayFromLatest(away)
      setScrollPosition(
        away ? Math.min(99, Math.max(1, Math.round((node.scrollTop / max) * 100))) : 100,
      )
    }
    node.verticalScrollBar.on("change", update)
    node.content.on("resize", update)
    node.viewport.on("resize", update)
    node.afterLayout(update)
    onCleanup(() => {
      node.verticalScrollBar.off("change", update)
      node.content.off("resize", update)
      node.viewport.off("resize", update)
      if (transcript === node) transcript = undefined
    })
  }
  const scrollToLatest = () => {
    queueMicrotask(() => {
      transcript?.scrollTo({ x: 0, y: Infinity })
    })
  }
  // Only session hydration requests an unconditional jump. Completion leaves
  // native sticky-scroll ownership alone, including while reading history.
  createEffect(() => {
    const tick = store.scrollTick()
    if (tick > 0) scrollToLatest()
  })
  createEffect(() => {
    const id = store.focusMessage()
    if (!id) return
    const all = store.messages()
    const index = all.findIndex((item) => item.id === id)
    if (index >= 0) {
      const needed = all.length - index + 10
      if (needed > renderLimit()) setRenderLimit(needed)
    }
    setTimeout(() => {
      transcript?.scrollChildIntoView(`msg-${id}`, { align: "start" })
      store.focusMessage(null)
    }, 0)
  })

  const clearPrompt = () => {
    promptHandle?.clear()
    store.promptText("")
    setInlineSelected(0)
  }

  const insertMention = (file: string) => {
    const token = mention()
    if (!token) return
    const text = promptText()
    const next = `${text.slice(0, token.at)}@${file} `
    promptHandle?.setText(next)
  }

  const chooseInline = (value: string) => {
    if (inlineKind() === "files") insertMention(value)
    else {
      promptHandle?.setText(value)
      promptHandle?.submit()
    }
  }

  const submit = async (text: string, images: PromptImage[] = []): Promise<boolean> => {
    const value = text.trim()
    if (!value && images.length === 0) return true
    if (images.length === 0 && inlineKind()) {
      const item = inlineItems()[inlineSelected()]
      if (item) {
        if (inlineKind() === "files") {
          insertMention(item.value)
          return false
        }
        return executeCommand(item.value)
      }
      // No suggestion: fall through so unknown commands and plain @ text still work.
    }
    if (images.length === 0 && value.startsWith("/")) {
      return executeCommand(value)
    }
    if (images.length === 0 && value.startsWith("!")) {
      void (async () => {
        if (!store.session()) await store.createSession()
        await store.runShell(value.slice(1).trim())
      })()
      return true
    }
    if (images.length === 0 && isQuickNote(value)) {
      void store.quickNote(value.slice(1).trim())
      return true
    }
    return store.sendPrompt(value, { images })
  }

  const toggleToolDetails = () => {
    const latest = [...store.messages()].reverse().find((message) => message.toolCalls.length > 0)
    if (!latest) return
    const ids = latest.toolCalls.map((tool) => tool.id)
    const collapse = ids.every((id) => store.isToolExpanded(id))
    store.expandedTools((current) =>
      collapse ? current.filter((id) => !ids.includes(id)) : [...new Set([...current, ...ids])],
    )
  }

  const executeCommand = async (raw: string): Promise<boolean> => {
    try {
      return (await dispatchCommand(raw)) !== false
    } catch (error) {
      store.notify(error instanceof Error ? error.message : String(error), "error")
      return false
    }
  }

  const handoffBuddy = (brief: string) => {
    const value = brief.trim()
    if (!value) return
    const existing = promptHandle?.value() ?? store.promptText()
    const next = existing.trim().length > 0 ? `${existing.trimEnd()}\n\n${value}` : value
    store.closeDialog()
    promptHandle?.setText(next)
    store.notify("Buddy suggestion added to the prompt; review and send when ready.", "info")
  }

  const dispatchCommand = async (raw: string): Promise<boolean | undefined> => {
    const name = raw.trim().split(/\s+/)[0] ?? raw.trim()
    switch (name.toLowerCase()) {
      case "/help":
        store.openDialog({ type: "help" })
        return
      case "/connect":
        await store.reloadAuth()
        store.openDialog({ type: "connect" })
        return
      case "/models":
        store.openDialog({ type: "models" })
        void store.reloadModels()
        return
      case "/sessions":
        await store.reloadSessions()
        store.openDialog({ type: "sessions" })
        return
      case "/tree":
        await store.reloadSessions()
        store.openDialog({ type: "tree" })
        return
      case "/summary":
        if (!store.session()) {
          store.notify("Open a session before summarizing", "warning")
          return false
        }
        store.openDialog({ type: "summary" })
        void store.reloadBranchSummary()
        return
      case "/new":
        await store.createSession()
        store.notify("New session", "success")
        return
      case "/turns":
        await store.reloadCheckpoints()
        store.openDialog({ type: "turns" })
        return
      case "/fork":
        await store.forkSession()
        return
      case "/plan":
        await store.setMode("plan")
        return
      case "/build":
        await store.setMode("build")
        return
      case "/effort":
        store.openDialog({ type: "effort" })
        return
      case "/permissions": {
        const order = ["ask", "auto-edit", "yolo"] as const
        const index = order.indexOf(store.permissionMode())
        await store.setPermissionMode(order[(index + 1) % order.length] ?? "ask")
        const profile = store.meta()?.capabilities.permission_profile ?? "default"
        store.notify(`Permissions: ${store.permissionMode()} · profile ${profile}`, "info")
        return
      }
      case "/reasoning":
        store.toggleReasoningVisibility()
        return
      case "/tools":
        toggleToolDetails()
        return
      case "/todos":
        store.openDialog({ type: "todos" })
        return
      case "/paste-image":
        promptHandle?.pasteImage()
        return
      case "/quit":
        store.shutdown()
        renderer.destroy()
        setTimeout(() => process.exit(0), 20)
        return true
      case "/cost":
        await store.refreshUsage()
        store.openDialog({ type: "cost" })
        return
      case "/checkpoints":
        if (!store.session()) store.notify("Start a session first", "warning")
        else {
          await store.reloadCheckpoints()
          store.openDialog({ type: "checkpoints" })
        }
        return
      case "/skills":
        store.openDialog({ type: "skills" })
        return
      case "/learned":
        store.openDialog({ type: "learned" })
        return
      case "/mcp":
        store.openDialog({ type: "mcp" })
        void store.reloadMcp()
        return
      case "/agents":
        store.openDialog({ type: "agents" })
        void store.reloadTeam()
        return
      case "/tasks":
        if (!store.session()) {
          store.notify("Open a session to inspect tasks", "warning")
          return false
        }
        store.openDialog({ type: "tasks" })
        void store.reloadTasks()
        return
      case "/buddy": {
        const question = raw.trim().slice(name.length).trim()
        store.openDialog({ type: "buddy", question: question || undefined })
        return true
      }
      case "/context":
        if (!store.session()) {
          store.notify("Open a session to inspect context", "warning")
          return false
        }
        store.openDialog({ type: "context" })
        void store.reloadContext()
        return
      case "/memory":
        store.openDialog({ type: "memory" })
        return
      case "/doctor":
        await store.reloadAuth()
        store.openDialog({ type: "doctor" })
        return
      case "/theme":
        store.openDialog({ type: "theme" })
        return
      case "/rewind": {
        if (!store.session()) store.notify("Start a session first", "warning")
        else {
          const value = Number.parseInt(raw.trim().split(/\s+/)[1] ?? "1", 10)
          store.openDialog({
            type: "rewind",
            steps: Number.isFinite(value) ? value : 1,
            label: "rewind",
          })
        }
        return
      }
      case "/undo":
        if (!store.session()) store.notify("Start a session first", "warning")
        else store.openDialog({ type: "rewind", steps: 1, label: "undo" })
        return
      case "/compact":
        await store.compact()
        return
      case "/execute-plan":
        await store.executePlan()
        return
      case "/update":
        await store.applyUpdate()
        return
      case "/init": {
        const focus = raw.trim().slice(name.length).trim()
        if (store.running()) {
          store.notify("A run is already active; wait or cancel it first", "warning")
          return false
        }
        await store.initMemory()
        return store.sendPrompt(initPrompt(store.workspacePath(), focus), {
          display: "Create or update AGENTS.md and .siwah/project.md for this repository.",
        })
      }
      case "/timing":
        store.openDialog({ type: "timing" })
        return true
      case "/export":
      case "/handoff": {
        if (!store.session()) {
          store.notify("Open a session before exporting", "warning")
          return false
        }
        const format =
          name === "/handoff"
            ? "handoff"
            : raw.trim().slice(name.length).trim().toLowerCase() || "markdown"
        if (
          format !== "markdown" &&
          format !== "json" &&
          format !== "jsonl" &&
          format !== "html" &&
          format !== "patch" &&
          format !== "handoff"
        ) {
          store.notify("Use /export [markdown|json|jsonl|html|patch|handoff]", "warning")
          return false
        }
        store.openDialog({ type: "export", format })
        return true
      }
      case "/pending":
        store.openDialog({ type: "pending" })
        return true
      case "/find":
        store.openDialog({ type: "find", query: raw.trim().slice(name.length).trim() })
        return true
      case "/change":
      case "/changes": {
        const target = raw.trim().slice(name.length).trim()
        store.openDialog({
          type: "changes",
          scope: target === "workspace" ? "workspace" : "turn",
          checkpointId: target && target !== "workspace" ? target : undefined,
        })
        return true
      }
      case "/review": {
        const target = raw.trim().slice(name.length).trim()
        return store.sendPrompt(reviewPrompt(store.workspacePath(), target), {
          display: target ? `Review changes: ${target}` : "Review uncommitted changes",
        })
      }
      case "/learn": {
        const target = raw.trim().slice(name.length).trim()
        return store.sendPrompt(learnPrompt(target), {
          display: target ? `Learn from this session: ${target}` : "Learn from this session",
        })
      }
      default:
        if (name.toLowerCase().startsWith("/skill:")) {
          const skillName = name.slice("/skill:".length)
          return store.runSkillCommand(skillName, raw.trim().slice(name.length).trim())
        }
        return store.runCustomCommand(name, raw.trim().slice(name.length).trim())
    }
  }

  const hasTextSelection = () => (renderer.getSelection()?.getSelectedText() ?? "").length > 0

  useKeyboard((key) => {
    if (key.name.toLowerCase() !== "escape") lastEscape = 0
    // The modal is above the inline permission card. Never resolve a hidden
    // request from text intended for a dialog (for example an API key).
    if (store.dialog()) return
    // The question owns ordinary keys. Its configured cancel binding dismisses
    // the question; Ctrl+C still falls through to copy.
    if (store.question() && !store.permission()) {
      if (bindingMatches(key, keybinds.cancel)) {
        key.stopPropagation()
        void store.answerQuestion(null)
        return
      }
      if (!bindingMatches(key, keybinds.copy)) return
    }
    if (store.running() && bindingMatches(key, keybinds.cancel)) {
      key.stopPropagation()
      if (hasTextSelection()) {
        renderer.clearSelection()
        return
      }
      void store.abort()
      return
    }
    if (store.permission() && !bindingMatches(key, keybinds.copy)) return

    if (!inlineKind() && promptText() === "" && (key.name === "up" || key.name === "down")) {
      const value = key.name === "up" ? store.historyPrevious() : store.historyNext()
      if (value !== null) {
        key.stopPropagation()
        promptHandle?.setText(value)
        return
      }
    }

    if (bindingMatches(key, keybinds.palette)) {
      key.stopPropagation()
      store.openDialog({ type: "palette" })
      return
    }
    if (bindingMatches(key, keybinds.history)) {
      key.stopPropagation()
      store.openDialog({ type: "history" })
      return
    }
    if (bindingMatches(key, keybinds.jumpLatest)) {
      key.stopPropagation()
      scrollToLatest()
      return
    }
    if (bindingMatches(key, keybinds.toolDetails)) {
      key.stopPropagation()
      toggleToolDetails()
      return
    }
    if (bindingMatches(key, keybinds.copy)) {
      key.stopPropagation()
      const selected = promptHandle?.selection() ?? ""
      const transcript =
        selected.length > 0 ? "" : (renderer.getSelection()?.getSelectedText() ?? "")
      const text = selected.length > 0 ? selected : transcript
      if (text.length === 0) {
        store.notify("Nothing selected; use /quit to exit siwah", "info")
        return
      }
      let copied = false
      try {
        if (renderer.isOsc52Supported()) copied = renderer.copyToClipboardOSC52(text)
      } catch {
        copied = false
      }
      if (!copied) copied = copyText(text)
      if (copied) {
        store.notify(`Copied ${text.length} characters`, "success")
        if (selected.length > 0) promptHandle?.clearSelection()
        else renderer.clearSelection()
      } else {
        store.notify("Copy failed; select the text and try again", "warning")
      }
      return
    }
    if (bindingMatches(key, keybinds.mode)) {
      key.stopPropagation()
      void store.setMode(store.currentMode() === "build" ? "plan" : "build")
      return
    }
    if (bindingMatches(key, keybinds.help) && promptText().length === 0) {
      key.stopPropagation()
      store.openDialog({ type: "help" })
      return
    }

    if (inlineKind()) {
      const last = () => Math.max(0, inlineItems().length - 1)
      if (key.name === "up") {
        key.stopPropagation()
        setInlineSelected((value) => Math.max(0, value - 1))
      } else if (key.name === "down") {
        key.stopPropagation()
        setInlineSelected((value) => Math.min(last(), value + 1))
      } else if (key.name === "pageup") {
        key.stopPropagation()
        setInlineSelected((value) => Math.max(0, value - 7))
      } else if (key.name === "pagedown") {
        key.stopPropagation()
        setInlineSelected((value) => Math.min(last(), value + 7))
      } else if (key.name === "home") {
        key.stopPropagation()
        setInlineSelected(0)
      } else if (key.name === "end") {
        key.stopPropagation()
        setInlineSelected(last())
      } else if (key.name === "return" && inlineKind() === "files" && inlineItems().length > 0) {
        key.stopPropagation()
        const item = inlineItems()[inlineSelected()]
        if (item) chooseInline(item.value)
      } else if (bindingMatches(key, keybinds.cancel)) {
        key.stopPropagation()
        setInlineDismissed(promptText())
        lastEscape = 0
      }
      return
    }

    if (bindingMatches(key, keybinds.pageUp) || bindingMatches(key, keybinds.pageDown)) {
      key.stopPropagation()
      transcript?.scrollBy(
        (bindingMatches(key, keybinds.pageUp) ? -1 : 1) *
          Math.max(1, (transcript?.verticalScrollBar.viewportSize ?? 10) - 2),
      )
      return
    }

    if (bindingMatches(key, keybinds.cancel)) {
      key.stopPropagation()
      if (hasTextSelection()) {
        renderer.clearSelection()
      } else if (promptText().length > 0) {
        clearPrompt()
        lastEscape = 0
      } else {
        const now = Date.now()
        if (
          now - lastEscape < 500 &&
          store.session() &&
          !inlineKind() &&
          promptText() === "" &&
          !store.dialog() &&
          !store.permission() &&
          !store.question()
        ) {
          store.openDialog({ type: "rewind" })
        }
        lastEscape = now
      }
    }
  })

  const messages = () => store.messages()
  const backgroundWork = createMemo(() =>
    backgroundWorkSummary(store.messages(), store.backgroundActors()),
  )
  const transcriptMessages = createMemo(() => {
    const all = messages()
    const limit = renderLimit()
    return all.length > limit ? all.slice(-limit) : all
  })
  const hiddenMessages = () => Math.max(0, messages().length - transcriptMessages().length)
  const todosAllDone = () => {
    const items = store.todos()
    return items.length > 0 && items.every((item) => item.status === "done")
  }
  const showTodoPanel = () => store.todos().length > 0 && !store.todosHidden() && !todosAllDone()
  const small = () => dimensions().width < 60
  // Viewport size changes density, never the empty-state layout or input owner.
  const zen = () => messages().length === 0 && store.todos().length === 0 && !activityVisible()
  const welcomeSize = () => welcomeGeometry(dimensions().width, dimensions().height)
  const zenWidth = () => welcomeSize().width
  const monolith = () =>
    zen() || (messages().length > 0 && dimensions().width >= 40 && dimensions().height >= 20)
  const minimalComposer = () => zen() || next()
  const composerLayoutWidth = () => {
    if (zen()) return zenWidth() - 6 - welcomeSize().padding * 2
    if (next()) return nextShellWidth(dimensions().width) - 10
    if (monolith()) return dimensions().width - 8
    return dimensions().width - 6
  }

  // Session polling belongs to the shell, not to a reactive effect generation.
  const backgroundPoller = createSerialPoller(() => store.reloadSessions({ quiet: true }))
  const shouldPollSessions = createMemo(() => {
    if (store.connection() !== "online") return false
    const active = store.session()?.id
    return store
      .visibleProjectSessions()
      .some((session) => session.id !== active && store.sessionRunning(session))
  })
  createEffect(() => backgroundPoller.setEnabled(shouldPollSessions()))
  onCleanup(() => {
    backgroundPoller.dispose()
  })
  const [bottomSpace, setBottomSpace] = createSignal(0)
  let spacer: BoxRenderable | undefined
  const [footerHeight, setFooterHeight] = createSignal(8)
  const overlayBottom = () => footerHeight() + (zen() ? bottomSpace() : 0)
  let footer: BoxRenderable | undefined
  const composer = () => (
    <PromptBox
      embedded
      minimal={minimalComposer()}
      monolith={monolith()}
      next={next()}
      modeKey={keybinds.mode}
      layoutWidth={composerLayoutWidth()}
      mode={store.currentMode()}
      stats={store.contextSummary()}
      statsColor={store.contextTone()}
      onHeightChange={(height) => store.promptHeight(height)}
      onFocusChange={setPromptFocused}
      placeholder={
        store.runtimeError()
          ? "Daemon unavailable — start `siwah serve`"
          : zen()
            ? "Where shall we begin?"
            : next() && store.running()
              ? "Steer the active run or ask a follow-up…"
              : monolith()
                ? "Ask anything about your code…"
                : "Ask siwah to change something…"
      }
      onChange={(value) => {
        store.promptText(value)
        setInlineSelected(0)
        setInlineDismissed(null)
      }}
      onSubmit={submit}
      onReady={(handle) => {
        promptHandle = handle
        handle.focus()
      }}
    />
  )
  const gateActive = () => Boolean(store.permission() || store.question())
  const activity = () => (
    <ActivityBar
      gate={gateActive()}
      away={messages().length > 0 && awayFromLatest()}
      position={scrollPosition()}
      jumpKey={keybinds.jumpLatest}
      cancelKey={keybinds.cancel}
      onJump={scrollToLatest}
    />
  )
  const activityVisible = () =>
    store.running() ||
    Boolean(store.permission()) ||
    Boolean(store.question()) ||
    Boolean(backgroundWork()) ||
    (messages().length > 0 && awayFromLatest())

  return (
    <box flexDirection="column" width="100%" height="100%" backgroundColor={theme.background}>
      <Show when={small() && !zen()}>
        <text fg={theme.warning} paddingX={2} wrapMode="none" height={1} flexShrink={0}>
          {clipCells(
            "Terminal narrower than 60 columns; some controls are clipped.",
            Math.max(1, dimensions().width - 4),
          )}
        </text>
      </Show>
      <box height={0} flexGrow={zen() ? 1 : 0} flexShrink={0} />
      {/* Active transcripts must consume only the space left by the composer dock.
          Keep the welcome region intrinsic-sized so its centered layout is unchanged. */}
      <box
        id="transcript-region"
        flexDirection="row"
        flexGrow={zen() ? 0 : 1}
        flexShrink={1}
        flexBasis={zen() ? "auto" : 0}
        minHeight={0}
        width="100%"
        overflow="hidden"
      >
        <box
          flexDirection="column"
          flexGrow={1}
          minWidth={0}
          minHeight={0}
          onMouseDown={() => promptHandle?.focus()}
        >
          <Show when={messages().length === 0} fallback={null}>
            {renderWelcome()}
          </Show>
          <Show when={messages().length > 0} fallback={null}>
            <Show when={hiddenMessages() > 0}>
              <box
                id="transcript-earlier"
                flexDirection="row"
                width="100%"
                paddingX={next() ? nextContentInset(dimensions().width) : 2}
                height={1}
                flexShrink={0}
                onMouseDown={(event) => {
                  event.stopPropagation()
                  if (event.button === 0) {
                    setRenderLimit((value) => value + TRANSCRIPT_WINDOW)
                  }
                }}
              >
                <text fg={theme.muted} wrapMode="none">
                  {`↑ ${hiddenMessages()} earlier messages · click to load`}
                </text>
              </box>
            </Show>
            <scrollbox
              id="transcript"
              ref={trackScroll}
              flexGrow={1}
              flexShrink={1}
              flexBasis={0}
              minHeight={0}
              width="100%"
              stickyScroll
              stickyStart="bottom"
              scrollX={false}
              viewportCulling
              scrollAcceleration={scrollAcceleration}
              paddingX={next() ? nextContentInset(dimensions().width) : 2}
              paddingTop={1}
              scrollbarOptions={{ visible: false }}
              verticalScrollbarOptions={{ visible: false }}
            >
              <Index each={transcriptMessages()}>
                {(message, index) => {
                  const previous = () => transcriptMessages()[index - 1]
                  const separate = () => {
                    const prior = previous()
                    const current = message()
                    if (!next()) {
                      return Boolean(
                        prior?.role === "assistant" &&
                          prior.toolCalls.length > 0 &&
                          !prior.content.trim() &&
                          current.role === "assistant" &&
                          current.content.trim(),
                      )
                    }
                    if (prior?.role !== "assistant" || prior.toolCalls.length === 0) {
                      return false
                    }
                    if (current.role === "user") return true
                    if (current.role !== "assistant") return false
                    // Tool-only steps stack tightly; replies and user turns separate.
                    return (
                      current.content.trim().length > 0 ||
                      (current.toolCalls.length === 0 && current.reasoning.trim().length > 0)
                    )
                  }
                  return (
                    <MessageView
                      message={message()}
                      document={next()}
                      separateFromTools={separate()}
                    />
                  )
                }}
              </Index>
              <BackgroundCompletions />
              <RunNotice />
            </scrollbox>
          </Show>
        </box>
      </box>

      <Show
        when={!store.question() && !store.permission() && !store.dialog() && inlineKind() !== null}
      >
        <InlineHost
          selected={inlineSelected()}
          bottom={overlayBottom()}
          left={
            zen()
              ? Math.floor((dimensions().width - zenWidth()) / 2) + 2
              : next()
                ? nextContentInset(dimensions().width)
                : undefined
          }
          width={
            zen() ? zenWidth() - 4 : next() ? nextShellWidth(dimensions().width) - 4 : undefined
          }
          onSelect={(item) => chooseInline(item.value)}
          onMouseScroll={(direction, delta) => {
            const last = Math.max(0, inlineItems().length - 1)
            const step = Math.max(1, Math.abs(Math.round(delta)))
            setInlineSelected((value) =>
              Math.max(0, Math.min(last, value + (direction === "up" ? -step : step))),
            )
          }}
        />
      </Show>

      <box
        id="composer-dock"
        ref={(node) => {
          footer = node
        }}
        onSizeChange={() => {
          if (footer) setFooterHeight(footer.height)
        }}
        flexDirection="column"
        width={zen() ? zenWidth() : next() ? nextShellWidth(dimensions().width) : "100%"}
        alignSelf="center"
        flexShrink={0}
      >
        <Show when={showTodoPanel() && !zen() && !gateActive() && store.dialog()?.type !== "todos"}>
          <box width="100%" paddingX={2} flexShrink={0}>
            <TodoPanel />
          </box>
        </Show>
        <Show when={activityVisible()}>{activity()}</Show>
        <PermissionDialog cancelKey={keybinds.cancel} />
        <QuestionPanel cancelKey={keybinds.cancel} />
        {next() ? (
          <>
            {/* Keep the mounted PromptBox and its draft while the gate owns input. */}
            <box
              width="100%"
              flexShrink={0}
              paddingX={2}
              visible={!gateActive()}
              height={gateActive() ? 0 : "auto"}
              overflow="hidden"
            >
              <box
                id="composer-panel"
                flexDirection="column"
                width="100%"
                flexShrink={0}
                border
                borderStyle="rounded"
                borderColor={promptFocused() ? tokens.borderActive : tokens.borderSubtle}
                backgroundColor={tokens.surface}
                paddingX={zen() ? welcomeSize().padding : 2}
                paddingTop={zen() ? welcomeSize().padding : 1}
                paddingBottom={zen() ? welcomeSize().padding : 1}
              >
                {composer()}
              </box>
            </box>
            <Show when={!zen()}>
              <NextFooter composerIdentity={monolith()} next={next()} />
            </Show>
          </>
        ) : (
          <>
            {/* Keep the mounted PromptBox and its draft while the gate owns input. */}
            <box
              width="100%"
              flexShrink={0}
              paddingX={2}
              visible={!gateActive()}
              height={gateActive() ? 0 : "auto"}
              overflow="hidden"
            >
              <box
                id="composer-panel"
                flexDirection="column"
                width="100%"
                flexShrink={0}
                border={zen() || !monolith()}
                borderStyle="rounded"
                borderColor={promptFocused() ? theme.borderFocus : theme.border}
                backgroundColor={theme.panel}
                paddingX={zen() ? welcomeSize().padding : monolith() ? 2 : 0}
                paddingTop={zen() ? welcomeSize().padding : monolith() ? 1 : 0}
                paddingBottom={zen() ? welcomeSize().padding : monolith() ? 1 : 0}
              >
                {composer()}
                <Show when={!zen() && !monolith() && !gateActive()}>
                  <StatusBar embedded />
                </Show>
              </box>
            </box>
            <Show when={monolith() || gateActive()}>
              <Show when={!zen()}>
                <StatusBar composerIdentity />
              </Show>
            </Show>
          </>
        )}
        <Show when={zen()}>
          <PulseFooter layoutWidth={zenWidth()} classic={!next()} next={next()} />
          <Show when={welcomeSize().showExtras}>
            <UpdateNotice spaced />
          </Show>
        </Show>
      </box>
      <box
        ref={(node) => {
          spacer = node
        }}
        onSizeChange={() => {
          if (spacer) setBottomSpace(spacer.height)
        }}
        height={0}
        flexGrow={zen() ? 1 : 0}
        flexShrink={0}
      />
      <DialogHost
        dockBottom={overlayBottom()}
        dockLeft={zen() ? Math.floor((dimensions().width - zenWidth()) / 2) + 2 : 2}
        dockWidth={zen() ? zenWidth() - 4 : dimensions().width - 4}
        onCommand={(name) => void executeCommand(name)}
        onHistory={(text) => {
          promptHandle?.setText(text)
        }}
        onBuddyHandoff={handoffBuddy}
        canRestorePrompt={() => promptHandle?.empty() ?? false}
        onRestorePrompt={(text, attachments) => promptHandle?.restore(text, attachments)}
      />
      <ToastStack bottom={overlayBottom()} />
    </box>
  )
}
