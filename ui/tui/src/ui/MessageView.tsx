import { type MouseEvent, TextAttributes } from "@opentui/core"
import { createMemo, createSignal, For, Show } from "solid-js"
import { parseBackgroundResult } from "../backgroundResult"
import type { DiffBlock, ToolView, UiMessage } from "../state"
import { sanitizeTerminalText } from "../terminalText"
import { clipCells, ellipsis, lineCount, previewLines, toolCallSummary } from "../util"
import { BackgroundResultCard } from "./BackgroundResultCard"
import { useDimensions, useLayout, useStore, useTheme, useTokens } from "./context"
import { DiffView } from "./DiffView"
import { MarkdownText } from "./MarkdownText"
import { MAX_TOOL_LINES, ToolCard } from "./ToolCard"

const ASSISTANT_COLLAPSE_LINES = 16
const ASSISTANT_COLLAPSE_CHARS = 1600
const ASSISTANT_PREVIEW_LINES = 12
const ASSISTANT_PREVIEW_CHARS = 1400

function assistantPreview(content: string): string {
  let lines = content.split("\n").slice(0, ASSISTANT_PREVIEW_LINES)
  const fences: number[] = []
  lines.forEach((line, index) => {
    if (/^\s*```/.test(line)) fences.push(index)
  })
  if (fences.length % 2 === 1) {
    const open = fences[fences.length - 1] ?? -1
    if (open > 0) lines = lines.slice(0, open)
  }
  let preview = lines.join("\n")
  if (preview.length > ASSISTANT_PREVIEW_CHARS) {
    preview = `${preview.slice(0, ASSISTANT_PREVIEW_CHARS - 1).trimEnd()}…`
  }
  if (lines.length === 1 && /^\s*```/.test(lines[0] ?? "")) preview = lines[0] ?? ""
  return preview
}

export function MessageView(props: {
  message: UiMessage
  document?: boolean
  separateFromTools?: boolean
}) {
  const store = useStore()
  const theme = useTheme()
  const tokens = useTokens()
  const dimensions = useDimensions()
  const layout = useLayout()
  const next = () => layout === "next"
  const message = () => props.message
  let userDown: { x: number; y: number } | null = null
  let reasoningDown: { x: number; y: number } | null = null
  let assistantDown: { x: number; y: number } | null = null
  let toolDown: { x: number; y: number } | null = null
  const isClick = (down: { x: number; y: number } | null, event: MouseEvent): boolean => {
    if (!down || event.button !== 0) return false
    return Math.abs(event.x - down.x) <= 1 && Math.abs(event.y - down.y) <= 1
  }
  const toolContent = () => {
    const lines = message().content.split("\n")
    return { head: lines[0] ?? "", body: lines.slice(1).join("\n") }
  }
  const [toolExpanded, setToolExpanded] = createSignal(false)
  const toolPreview = () => previewLines(toolContent().body, toolExpanded() ? MAX_TOOL_LINES : 4)
  const collapsedToolHead = () =>
    clipCells(toolContent().head, Math.max(20, dimensions().width - 12))
  const toolHeadTruncated = () => collapsedToolHead() !== toolContent().head
  const toolHead = () => (toolExpanded() ? toolContent().head : collapsedToolHead())
  const canExpandTool = () => toolHeadTruncated() || lineCount(toolContent().body) > 4
  const normalizePath = (path: string) => path.replace(/\\/g, "/").replace(/^\.\//, "")
  const toolPath = (tool: ToolView) => normalizePath(toolCallSummary(tool.name, tool.summary))
  const isEditTool = (tool: ToolView) =>
    tool.edited === true || (tool.name === "edit_file" && tool.status === "ok")
  const diffBindings = createMemo(() => {
    const available = new Set(message().diffs)
    const bindings = new Map<string, DiffBlock>()
    const editTools = message().toolCalls.filter(isEditTool)
    // Prefer explicit call identity, regardless of event ordering.
    for (const tool of editTools) {
      const diff = [...available].find(
        (item) => (item as DiffBlock & { tool_call_id?: string }).tool_call_id === tool.id,
      )
      if (diff) {
        bindings.set(tool.id, diff)
        available.delete(diff)
      }
    }
    // Older sessions only have paths. Consume exact matches once in call order;
    // suffix matching confuses names such as a.py and not-a.py.
    for (const tool of editTools) {
      if (bindings.has(tool.id)) continue
      const diff = [...available].find(
        (item) =>
          !(item as DiffBlock & { tool_call_id?: string }).tool_call_id &&
          normalizePath(item.path) === toolPath(tool),
      )
      if (diff) {
        bindings.set(tool.id, diff)
        available.delete(diff)
      }
    }
    return { bindings, remaining: [...available] }
  })
  const diffFor = (tool: ToolView) => diffBindings().bindings.get(tool.id)
  const remainingDiffs = () => diffBindings().remaining
  const toolIds = createMemo(() => message().toolCalls.map((tool) => tool.id))
  const toolsById = createMemo(() => new Map(message().toolCalls.map((tool) => [tool.id, tool])))
  const toolOnly = () =>
    message().role === "assistant" && message().toolCalls.length > 0 && !message().content.trim()
  const hasReasoning = () => store.showReasoning() && message().reasoning.trim().length > 0
  const backgroundResult = createMemo(() => {
    if (message().role !== "system") return null
    const parsed = parseBackgroundResult(message().content)
    if (!parsed) return null
    const meta = message().background
    return {
      ...parsed,
      ...(meta?.kind ? { kind: sanitizeTerminalText(meta.kind) } : {}),
      ...(meta?.status ? { status: sanitizeTerminalText(meta.status) } : {}),
      ...(meta?.title ? { title: sanitizeTerminalText(meta.title) } : {}),
      ...(meta?.actorId ? { actorId: sanitizeTerminalText(meta.actorId) } : {}),
    }
  })
  const [expanded, setExpanded] = createSignal(false)
  const [assistantExpanded, setAssistantExpanded] = createSignal(false)
  const longUserMessage = () =>
    message().role === "user" &&
    (lineCount(message().content) > 3 || message().content.length > 600)
  const longAssistant = () =>
    next() &&
    message().role === "assistant" &&
    !message().streaming &&
    (lineCount(message().content) > ASSISTANT_COLLAPSE_LINES ||
      message().content.length > ASSISTANT_COLLAPSE_CHARS)

  return (
    <box
      id={`msg-${message().id}`}
      flexDirection="column"
      width="100%"
      flexGrow={0}
      flexShrink={0}
      marginTop={props.separateFromTools ? (next() ? 2 : 1) : 0}
      marginBottom={
        next()
          ? message().role === "assistant" && message().toolCalls.length > 0
            ? 0
            : 1
          : toolOnly()
            ? 0
            : 1
      }
    >
      <Show when={message().unapplied}>
        <text fg={theme.warning} paddingX={1}>
          Correction not applied · recover with /pending
        </text>
      </Show>
      <Show when={next() && message().role === "system"}>
        <text fg={tokens.textSecondary} attributes={TextAttributes.BOLD} wrapMode="none">
          {"SPECIALIST"}
        </text>
      </Show>
      <Show when={message().role === "system"}>
        <Show
          when={backgroundResult()}
          fallback={
            <box
              border={["left"]}
              borderColor={theme.accentAlt}
              paddingX={2}
              flexDirection="column"
            >
              <text fg={theme.muted} attributes={TextAttributes.BOLD} wrapMode="none">
                background result
              </text>
              <text fg={theme.muted} wrapMode="word">
                {sanitizeTerminalText(message().content)}
              </text>
            </box>
          }
        >
          {(result) => (
            <BackgroundResultCard
              kind={result().kind}
              status={result().status}
              title={result().title}
              actorId={result().actorId}
              text={result().text}
              error={result().error}
            />
          )}
        </Show>
      </Show>
      <Show when={message().role === "user"}>
        <box
          id={`user-surface-${message().id}`}
          flexDirection="row"
          width="100%"
          minWidth={0}
          flexShrink={0}
          paddingX={next() ? 0 : 1}
          backgroundColor={next() ? tokens.surface : theme.panelAlt}
          gap={1}
          onMouseDown={(event) => {
            if (event.button === 0) userDown = { x: event.x, y: event.y }
          }}
          onMouseUp={(event) => {
            if (isClick(userDown, event) && longUserMessage()) {
              setExpanded((value) => !value)
            }
            userDown = null
          }}
        >
          <text
            fg={next() ? tokens.accent : theme.accent}
            attributes={TextAttributes.BOLD}
            width={1}
            flexShrink={0}
            wrapMode="none"
          >
            {"›"}
          </text>
          <box flexDirection="column" flexGrow={1} flexBasis={0} minWidth={0}>
            <Show
              when={longUserMessage() && !expanded()}
              fallback={
                <text fg={theme.text} wrapMode="word">
                  {message().content}
                </text>
              }
            >
              <text fg={theme.text} wrapMode="word">
                {ellipsis(message().content.split("\n")[0] ?? "", 110)}
              </text>
            </Show>
            <Show when={longUserMessage()}>
              <box flexDirection="row" gap={1} minWidth={0}>
                <text fg={theme.accent} wrapMode="none" flexShrink={0}>
                  {expanded() ? "▾" : "▸"}
                </text>
                <text fg={theme.muted} wrapMode="word" flexShrink={1} minWidth={0}>
                  {expanded()
                    ? "Collapse message"
                    : lineCount(message().content) > 1
                      ? `[pasted ~${lineCount(message().content)} lines] · expand`
                      : "[long prompt] · expand"}
                </text>
              </box>
            </Show>
            <Show when={(message().images?.length ?? 0) > 0}>
              <box flexDirection="column" marginTop={message().content ? 1 : 0} minWidth={0}>
                <For each={message().images}>
                  {(image) => (
                    <box flexDirection="row" gap={1} minWidth={0}>
                      <text
                        fg={theme.accent}
                        bg={theme.selection}
                        attributes={TextAttributes.BOLD}
                        wrapMode="none"
                        flexShrink={0}
                      >
                        {" file "}
                      </text>
                      <text fg={theme.muted} wrapMode="word" flexShrink={1} minWidth={0}>
                        {image.name ?? image.mime}
                      </text>
                    </box>
                  )}
                </For>
              </box>
            </Show>
          </box>
        </box>
      </Show>

      <Show when={message().role === "tool"}>
        <box
          border={["left"]}
          borderColor={theme.border}
          paddingLeft={1}
          paddingX={2}
          flexDirection="column"
          onMouseDown={(event) => {
            if (event.button === 0) toolDown = { x: event.x, y: event.y }
          }}
          onMouseUp={(event) => {
            if (isClick(toolDown, event) && canExpandTool()) setToolExpanded((value) => !value)
            toolDown = null
          }}
        >
          <text fg={theme.tool} attributes={TextAttributes.BOLD} wrapMode="word">
            {toolHead()}
          </text>
          <For each={toolPreview().lines}>
            {(line) => (
              <text fg={theme.muted} wrapMode="word">
                {line || " "}
              </text>
            )}
          </For>
          <Show when={canExpandTool()}>
            <box>
              <text fg={theme.dim} wrapMode="none">
                {toolExpanded()
                  ? toolPreview().hidden > 0
                    ? `… ${toolPreview().hidden} lines omitted (display limit ${MAX_TOOL_LINES}) · click to collapse`
                    : "… click to collapse"
                  : toolPreview().hidden > 0
                    ? `… ${toolPreview().hidden} more lines · click to expand`
                    : "… full command · click to expand"}
              </text>
            </box>
          </Show>
        </box>
      </Show>

      <Show when={message().role === "assistant"}>
        <box
          flexDirection="column"
          paddingLeft={next() || props.document ? 0 : 1}
          paddingRight={props.document ? 0 : 1}
          width="100%"
          minWidth={0}
          flexShrink={0}
        >
          <Show when={hasReasoning()}>
            <box flexDirection="column" flexGrow={0} flexShrink={0}>
              <box
                flexDirection="row"
                height={1}
                flexShrink={0}
                gap={1}
                onMouseDown={(event) => {
                  if (event.button === 0) reasoningDown = { x: event.x, y: event.y }
                }}
                onMouseUp={(event) => {
                  if (isClick(reasoningDown, event)) store.toggleReasoning(message().id)
                  reasoningDown = null
                }}
              >
                <text fg={theme.dim} wrapMode="none">
                  {message().reasoningOpen ? "▾" : "▸"}
                </text>
                <text fg={theme.muted} wrapMode="none">
                  reasoning
                </text>
                <Show when={!message().streaming}>
                  <text fg={theme.dim} wrapMode="none">
                    {`· ${
                      message().reasoning.trim().split("\n").length
                    } ${message().reasoning.trim().split("\n").length === 1 ? "line" : "lines"}`}
                  </text>
                </Show>
              </box>
              <Show when={message().reasoningOpen}>
                <box paddingLeft={1} border={["left"]} borderColor={theme.border} marginLeft={1}>
                  <text fg={theme.muted} wrapMode="word">
                    {message().reasoning}
                  </text>
                </box>
              </Show>
            </box>
          </Show>

          <Show when={message().content.trim().length > 0}>
            <box flexDirection="column" width="100%" minWidth={0} flexGrow={0} flexShrink={0}>
              <Show
                when={!longAssistant() || assistantExpanded()}
                fallback={
                  <MarkdownText content={assistantPreview(message().content)} streaming={false} />
                }
              >
                <MarkdownText content={message().content} streaming={message().streaming} />
              </Show>
              <Show when={longAssistant()}>
                <box
                  flexDirection="row"
                  gap={1}
                  height={1}
                  flexShrink={0}
                  minWidth={0}
                  onMouseDown={(event) => {
                    if (event.button === 0) {
                      assistantDown = { x: event.x, y: event.y }
                    }
                  }}
                  onMouseUp={(event) => {
                    if (isClick(assistantDown, event)) {
                      setAssistantExpanded((value) => !value)
                    }
                    assistantDown = null
                  }}
                >
                  <text fg={tokens.accent} wrapMode="none" flexShrink={0}>
                    {assistantExpanded() ? "▾" : "▸"}
                  </text>
                  <text fg={tokens.textTertiary} wrapMode="none" flexShrink={1} minWidth={0}>
                    {assistantExpanded()
                      ? `Collapse response · ${lineCount(message().content)} lines`
                      : `Show full response · ${lineCount(message().content)} lines`}
                  </text>
                </box>
              </Show>
            </box>
          </Show>

          <Show when={message().toolCalls.length > 0}>
            <box
              flexDirection="column"
              flexGrow={0}
              flexShrink={0}
              minWidth={0}
              marginTop={message().content.trim() ? 1 : 0}
            >
              <For each={toolIds()}>
                {(id, index) => {
                  const initial = toolsById().get(id)
                  if (!initial) return null
                  const tool = () => toolsById().get(id) ?? initial
                  return (
                    <ToolCard tool={tool()} diff={diffFor(tool())} alternate={index() % 2 === 1} />
                  )
                }}
              </For>
            </box>
          </Show>

          <Show when={remainingDiffs().length > 0}>
            <box flexDirection="column" gap={1} marginTop={1}>
              <For each={remainingDiffs()}>
                {(diff) => <DiffView patch={diff.patch} path={diff.path} />}
              </For>
            </box>
          </Show>
        </box>
      </Show>
    </box>
  )
}
