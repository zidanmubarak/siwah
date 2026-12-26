import { useKeyboard } from "@opentui/solid"
import { createEffect, createResource, createSignal, For, Show } from "solid-js"
import type { Session } from "../api/client"
import type { UiMessage } from "../state"
import { sanitizeTerminalText } from "../terminalText"
import { useDimensions, useStore, useTheme } from "./context"
import { MessageView } from "./MessageView"
import { Modal } from "./Modal"

const TRANSCRIPT_WINDOW = 80

type TranscriptData = {
  session: Session
  messages: UiMessage[]
  running: boolean
}

export function ActorTranscriptDialog(props: {
  sessionId: string
  title?: string
  onClose: () => void
}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const [renderLimit, setRenderLimit] = createSignal(TRANSCRIPT_WINDOW)
  const [error, setError] = createSignal("")
  const [data, { refetch }] = createResource(
    () => props.sessionId,
    async (sessionId): Promise<TranscriptData | null> => {
      setError("")
      try {
        return await store.loadActorTranscript(sessionId)
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause))
        return null
      }
    },
  )
  createEffect(() => {
    props.sessionId
    setRenderLimit(TRANSCRIPT_WINDOW)
    setError("")
  })
  const refresh = () => {
    if (!data.loading) void refetch()
  }
  useKeyboard((key) => {
    if (key.ctrl || key.meta || key.shift) return
    if (key.name === "r") {
      key.stopPropagation()
      refresh()
    }
  })
  const session = () => data()?.session
  const messages = () => data()?.messages ?? []
  const toolCount = () => messages().reduce((total, message) => total + message.toolCalls.length, 0)
  const status = () =>
    sanitizeTerminalText(session()?.status ?? (data()?.running ? "running" : "idle"))
  const title = () =>
    `transcript · ${sanitizeTerminalText(props.title || session()?.title || props.sessionId)}`
  const width = () => Math.max(1, Math.min(110, dimensions().width - 4))
  const height = () => Math.max(1, Math.min(34, dimensions().height - 4))
  const visible = () => messages().slice(-renderLimit())
  const hidden = () => Math.max(0, messages().length - visible().length)
  const errorText = () => sanitizeTerminalText(error()).trim()
  const loadEarlier = () => setRenderLimit((value) => value + TRANSCRIPT_WINDOW)
  return (
    <Modal title={title()} width={width()} height={height()} onClose={props.onClose}>
      <box flexDirection="column" width="100%" minWidth={0}>
        <Show
          when={errorText()}
          fallback={
            <Show
              when={data()}
              fallback={
                <text fg={theme.dim} wrapMode="word">
                  Loading transcript…
                </text>
              }
            >
              <box flexDirection="row" gap={2} minWidth={0} flexShrink={0}>
                <text fg={theme.muted} wrapMode="word">
                  {`${status()} · ${messages().length} messages · ${toolCount()} ${toolCount() === 1 ? "tool call" : "tool calls"}`}
                </text>
                <text
                  id="actor-transcript-refresh"
                  fg={theme.accent}
                  wrapMode="none"
                  onMouseDown={(event) => {
                    event.stopPropagation()
                    if (event.button === 0) refresh()
                  }}
                >
                  {data.loading ? "refreshing…" : "r refresh"}
                </text>
                <text fg={theme.dim} wrapMode="none">
                  esc closes
                </text>
              </box>
              <Show when={messages().length === 0}>
                <text fg={theme.muted} wrapMode="word">
                  No messages yet.
                </text>
              </Show>
              <Show when={hidden() > 0}>
                <box
                  id="actor-transcript-earlier"
                  flexShrink={0}
                  minWidth={0}
                  onMouseDown={(event) => {
                    event.stopPropagation()
                    if (event.button === 0) loadEarlier()
                  }}
                >
                  <text fg={theme.accent} wrapMode="none">
                    {`↑ ${hidden()} earlier messages · click to load`}
                  </text>
                </box>
              </Show>
              <box flexDirection="column" width="100%" minWidth={0}>
                <For each={visible()}>{(message) => <MessageView message={message} />}</For>
              </box>
            </Show>
          }
        >
          {(message) => (
            <box flexDirection="column" gap={1} minWidth={0}>
              <text fg={theme.error} wrapMode="word">
                {`Error: ${message()}`}
              </text>
              <box
                id="actor-transcript-retry"
                onMouseDown={(event) => {
                  event.stopPropagation()
                  if (event.button === 0) refresh()
                }}
              >
                <text fg={theme.accent} wrapMode="none">
                  r retry · esc closes
                </text>
              </box>
            </box>
          )}
        </Show>
      </box>
    </Modal>
  )
}
