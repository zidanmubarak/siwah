import { type ScrollBoxRenderable, TextAttributes } from "@opentui/core"
import { useKeyboard } from "@opentui/solid"
import { createEffect, createSignal, For, onCleanup, Show } from "solid-js"
import { bindingMatches, formatBinding } from "../commands"
import type { QuestionState } from "../state"
import { sanitizeTerminalText } from "../terminalText"
import { clipCells } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import { gateGeometry } from "./gate"

export function QuestionPanel(props: { cancelKey: string }) {
  const store = useStore()
  return (
    <Show when={store.question()} keyed>
      {(request) => <QuestionContent request={request} cancelKey={props.cancelKey} />}
    </Show>
  )
}

function wrappedRows(value: string, width: number): number {
  const rowWidth = Math.max(1, width)
  let rows = 0
  for (const line of value.split("\n")) {
    let lineRows = 1
    let used = 0
    for (const token of line.split(/\s+/).filter(Boolean)) {
      const size = Bun.stringWidth(token)
      if (used === 0) {
        if (size <= rowWidth) used = size
        else {
          lineRows += Math.floor((size - 1) / rowWidth)
          used = ((size - 1) % rowWidth) + 1
        }
      } else if (used + 1 + size <= rowWidth) {
        used += 1 + size
      } else {
        lineRows += 1
        if (size <= rowWidth) used = size
        else {
          lineRows += Math.floor((size - 1) / rowWidth)
          used = ((size - 1) % rowWidth) + 1
        }
      }
    }
    rows += lineRows
  }
  return rows
}

function attributionLabel(request: QuestionState): string {
  const normalize = (value: string | undefined) =>
    sanitizeTerminalText(value ?? "")
      .replace(/\s+/g, " ")
      .trim()
  const subagent = normalize(request.subagent)
  if (subagent) return `from subagent ${subagent}`
  const child = normalize(request.childSessionId)
  if (child) return `from child ${child}`
  const task = normalize(request.taskCallId)
  if (task) return `from task ${task}`
  return ""
}

function QuestionContent(props: { request: QuestionState; cancelKey: string }) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const geometry = () => gateGeometry(dimensions().width, dimensions().height)
  const options = props.request.options
  const multiple = () => props.request.multiple === true
  const [selected, setSelected] = createSignal(0)
  const [chosen, setChosen] = createSignal<string[]>([])
  const [custom, setCustom] = createSignal(options.length === 0 && props.request.allow_custom)
  const [startIndex, setStartIndex] = createSignal(0)
  const [previewOverflow, setPreviewOverflow] = createSignal(false)
  const [previewAtBottom, setPreviewAtBottom] = createSignal(false)
  let customDraft = ""
  const available = () => !store.dialog() && !store.permission()
  const enabled = () => available() && !store.questionSubmitting()
  const visibleCount = () => Math.max(1, geometry().optionRows)
  const optionsOverflow = () => options.length > visibleCount()
  const visibleOptions = () => options.slice(startIndex(), startIndex() + visibleCount())
  const attribution = () => attributionLabel(props.request)
  const clampSelected = (value: number) =>
    Math.max(0, Math.min(Math.max(0, options.length - 1), value))
  const moveSelected = (value: number) => {
    if (options.length === 0) return
    setSelected(clampSelected(value))
  }
  let preview: ScrollBoxRenderable | undefined
  const previewMetrics = () => {
    const node = preview
    if (!node || node.isDestroyed) return { overflow: false, atBottom: false }
    const viewport = Math.max(1, node.height || geometry().questionRows)
    const max = Math.max(0, node.scrollHeight - viewport)
    return { overflow: max > 0.5, atBottom: node.scrollTop >= max - 0.5 }
  }
  const refreshPreview = () => {
    const metrics = previewMetrics()
    setPreviewOverflow(metrics.overflow)
    setPreviewAtBottom(metrics.atBottom)
  }
  const estimatedPreviewOverflow = () => {
    const description = !custom() ? (options[selected()]?.description ?? "") : ""
    const text = [props.request.question, description].filter(Boolean).join("\n")
    return wrappedRows(text, geometry().width) > geometry().questionRows
  }
  const showPreviewOverflow = () => previewOverflow() || estimatedPreviewOverflow()
  const scrollPreview = (direction: -1 | 1) => {
    const node = preview
    if (!node) return
    node.scrollBy(direction * Math.max(1, node.height || 1))
    refreshPreview()
  }
  const scrollOptions = (direction: -1 | 1, delta = 1) => {
    if (!optionsOverflow()) return
    const step = Math.max(1, Math.abs(Math.round(delta)))
    moveSelected(selected() + direction * step)
  }
  const answer = (value: string | null) => {
    if (enabled()) void store.answerQuestion(value)
  }
  const toggle = (label: string) => {
    if (!enabled()) return
    setChosen((current) =>
      current.includes(label) ? current.filter((item) => item !== label) : [...current, label],
    )
  }
  const submit = (customValue?: string) => {
    if (!multiple()) {
      if (customValue !== undefined) {
        if (customValue.trim()) answer(customValue)
        return
      }
      const option = options[selected()]
      if (option) answer(option.label)
      return
    }
    const values = [...chosen()]
    const extra = customValue?.trim()
    if (extra) values.push(extra)
    if (values.length > 0) answer(values.join("\n"))
  }
  const showCustom = () => {
    if (enabled() && props.request.allow_custom) setCustom(true)
  }
  createEffect(() => {
    const total = options.length
    const count = visibleCount()
    const current = selected()
    setStartIndex((start) => {
      if (total <= count) return 0
      const maxStart = total - count
      const clamped = Math.max(0, Math.min(start, maxStart))
      if (current < clamped) return Math.max(0, Math.min(current, maxStart))
      if (current >= clamped + count) return Math.max(0, Math.min(maxStart, current - count + 1))
      return clamped
    })
  })
  createEffect(() => {
    selected()
    const node = preview
    if (!node) return
    node.scrollTo({ x: 0, y: 0 })
    refreshPreview()
  })

  const trackPreview = (node: ScrollBoxRenderable) => {
    preview = node
    const update = () => {
      if (node.isDestroyed) return
      refreshPreview()
    }
    node.verticalScrollBar.on("change", update)
    node.content.on("resize", update)
    node.viewport.on("resize", update)
    node.afterLayout(update)
    onCleanup(() => {
      node.verticalScrollBar.off("change", update)
      node.content.off("resize", update)
      node.viewport.off("resize", update)
      if (preview === node) preview = undefined
    })
  }

  useKeyboard((key) => {
    if (!available()) return
    if (bindingMatches(key, props.cancelKey)) {
      key.stopPropagation()
      answer(null)
      return
    }
    if (!enabled() || key.ctrl || key.meta) return
    const name = key.name.toLowerCase()
    if (name === "pageup" || name === "pagedown") {
      key.stopPropagation()
      const direction = name === "pageup" ? -1 : 1
      const metrics = previewMetrics()
      const atEdge = direction < 0 ? (preview?.scrollTop ?? 0) <= 0 : metrics.atBottom
      if (metrics.overflow && !atEdge) {
        scrollPreview(direction)
      } else if (options.length > 0 && optionsOverflow()) {
        moveSelected(selected() + direction * visibleCount())
      } else if (metrics.overflow) {
        scrollPreview(direction)
      }
      return
    }
    if (custom()) {
      if (name === "tab" && options.length) {
        key.stopPropagation()
        setCustom(false)
      }
      return
    }
    if (name === "up" || name === "down") {
      key.stopPropagation()
      moveSelected(selected() + (name === "up" ? -1 : 1))
    } else if (name === "tab" && props.request.allow_custom) {
      key.stopPropagation()
      showCustom()
    } else if (multiple() && (name === "space" || name === " ")) {
      key.stopPropagation()
      const option = options[selected()]
      if (option) toggle(option.label)
    } else if (name === "return") {
      key.stopPropagation()
      submit()
    } else if (/^[1-8]$/.test(name)) {
      const option = options[Number(name) - 1]
      if (option) {
        key.stopPropagation()
        if (multiple()) toggle(option.label)
        else answer(option.label)
      }
    }
  })

  return (
    <box
      id="question-panel"
      visible={available()}
      backgroundColor={theme.panel}
      flexDirection="column"
      flexShrink={0}
      marginX={geometry().margin}
      marginBottom={1}
      paddingX={geometry().padding}
      paddingY={dimensions().height >= 28 ? 1 : 0}
    >
      <text fg={theme.accent} attributes={TextAttributes.BOLD}>
        {clipCells(`? ${props.request.header || "siwah needs your input"}`, geometry().width)}
      </text>
      <Show when={attribution()}>
        <text fg={theme.muted} wrapMode="none">
          {clipCells(attribution(), geometry().width)}
        </text>
      </Show>
      <scrollbox
        id="question-preview"
        ref={trackPreview}
        maxHeight={geometry().questionRows}
        flexShrink={0}
        scrollX={false}
        verticalScrollbarOptions={{ visible: false }}
        onMouseScroll={(event) => {
          if (!available()) return
          event.stopPropagation()
        }}
      >
        <text fg={theme.text} wrapMode="word">
          {props.request.question}
        </text>
        <Show when={!custom() && options[selected()]?.description}>
          {(description) => (
            <text fg={theme.muted} wrapMode="word">
              {description()}
            </text>
          )}
        </Show>
      </scrollbox>
      <Show
        when={custom()}
        fallback={
          <box
            id="question-options"
            flexDirection="column"
            flexShrink={0}
            onMouseScroll={(event) => {
              if (!available()) return
              event.stopPropagation()
              const direction = event.scroll?.direction
              if (direction !== "up" && direction !== "down") return
              if (!enabled()) return
              scrollOptions(direction === "up" ? -1 : 1, event.scroll?.delta ?? 1)
            }}
          >
            <For each={visibleOptions()}>
              {(option, index) => {
                const position = () => startIndex() + index()
                const active = () => position() === selected()
                return (
                  <text
                    fg={active() ? theme.accent : theme.text}
                    bg={active() ? theme.selection : undefined}
                    wrapMode="none"
                    onMouseOver={() => {
                      if (enabled()) setSelected(position())
                    }}
                    onMouseDown={(event) => {
                      event.stopPropagation()
                      if (event.button !== 0 || !enabled()) return
                      setSelected(position())
                      if (multiple()) toggle(option.label)
                      else answer(option.label)
                    }}
                  >
                    {clipCells(
                      `${active() ? "›" : " "} ${
                        multiple() ? (chosen().includes(option.label) ? "[x]" : "[ ]") : " "
                      } ${position() + 1}. ${option.label}`,
                      geometry().width,
                    )}
                  </text>
                )
              }}
            </For>
          </box>
        }
      >
        <input
          id="question-custom-input"
          focused={enabled()}
          maxLength={4000}
          value={customDraft}
          onInput={(value) => {
            customDraft = value
          }}
          textColor={theme.text}
          backgroundColor={theme.panelAlt}
          focusedBackgroundColor={theme.panelAlt}
          placeholder="Type an answer"
          onSubmit={() => submit(customDraft)}
        />
      </Show>
      <Show
        when={store.questionSubmitting()}
        fallback={
          <box flexDirection="row" flexWrap="wrap" gap={1}>
            <Show when={multiple()}>
              <text fg={theme.accent}>{`${chosen().length} selected`}</text>
            </Show>
            <Show when={options.length > 0}>
              <text fg={theme.dim}>{`${selected() + 1}/${options.length}`}</text>
            </Show>
            <text fg={theme.dim}>
              {custom()
                ? "Enter send"
                : multiple()
                  ? "Space toggle · Enter answer"
                  : "↑↓ select · Enter answer"}
            </text>
            <Show when={!custom() && optionsOverflow()}>
              <text fg={theme.muted}>{"↕ wheel scroll"}</text>
            </Show>
            <Show when={showPreviewOverflow()}>
              <text fg={theme.muted}>
                {previewAtBottom() ? "↑ more · PgUp/PgDn scroll" : "↓ more · PgUp/PgDn scroll"}
              </text>
            </Show>
            <Show when={props.request.allow_custom && options.length > 0}>
              <text
                fg={theme.accent}
                onMouseDown={(event) => {
                  event.stopPropagation()
                  if (event.button === 0 && enabled()) setCustom((value) => !value)
                }}
              >
                {custom() ? "Tab choices" : "Tab custom"}
              </text>
            </Show>
            <text
              fg={theme.muted}
              onMouseDown={(event) => {
                event.stopPropagation()
                if (event.button === 0) answer(null)
              }}
            >
              {`${formatBinding(props.cancelKey)} dismiss`}
            </text>
          </box>
        }
      >
        <text fg={theme.dim}>Sending answer…</text>
      </Show>
    </box>
  )
}
