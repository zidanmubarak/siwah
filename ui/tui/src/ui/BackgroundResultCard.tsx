import { TextAttributes } from "@opentui/core"
import { createMemo, Show } from "solid-js"
import { sanitizeTerminalText } from "../terminalText"
import type { Theme } from "../theme"
import { useTheme } from "./context"
import { MarkdownText } from "./MarkdownText"

function statusColor(theme: Theme, status: string): string | undefined {
  switch (status) {
    case "completed":
    case "ok":
    case "done":
    case "finished":
      return theme.success
    case "error":
    case "failed":
      return theme.error
    case "cancelled":
    case "canceled":
    case "killed":
      return theme.warning
    case "running":
      return theme.accent
    default:
      return theme.muted
  }
}

/** Readable card for a finished (or failed) background subagent or shell job. */
export function BackgroundResultCard(props: {
  kind: string
  status: string
  title: string
  actorId?: string
  text: string
  error?: string
}) {
  const theme = useTheme()
  const kind = createMemo(() => sanitizeTerminalText(props.kind).trim())
  const status = createMemo(() => sanitizeTerminalText(props.status).trim())
  const title = createMemo(() => sanitizeTerminalText(props.title).trim())
  const actorId = createMemo(() => sanitizeTerminalText(props.actorId ?? "").trim())
  const body = createMemo(() => sanitizeTerminalText(props.text))
  const error = createMemo(() => sanitizeTerminalText(props.error ?? "").trim())
  const tone = createMemo(() => statusColor(theme, status()))
  return (
    <box
      flexDirection="column"
      width="100%"
      minWidth={0}
      flexShrink={0}
      border={["left"]}
      borderColor={tone()}
      paddingX={2}
    >
      <box flexDirection="row" gap={1} minWidth={0} flexShrink={0}>
        <Show when={kind()}>
          <text fg={theme.muted} bg={theme.panelAlt} wrapMode="none" flexShrink={0}>
            {` ${kind()} `}
          </text>
        </Show>
        <Show when={status()}>
          <text
            fg={tone()}
            bg={theme.panelAlt}
            attributes={TextAttributes.BOLD}
            wrapMode="none"
            flexShrink={0}
          >
            {` ${status()} `}
          </text>
        </Show>
        <Show when={title()}>
          <text
            fg={theme.text}
            attributes={TextAttributes.BOLD}
            wrapMode="word"
            flexShrink={1}
            minWidth={0}
          >
            {title()}
          </text>
        </Show>
      </box>
      <Show when={actorId()}>
        <text fg={theme.dim} wrapMode="none">
          {actorId()}
        </text>
      </Show>
      <Show when={body().trim().length > 0 || error()}>
        <box flexDirection="column" marginTop={1} minWidth={0}>
          <Show when={body().trim().length > 0}>
            <box flexDirection="column" width="100%" minWidth={0}>
              <MarkdownText content={body()} streaming={false} />
            </box>
          </Show>
          <Show when={error()}>
            <text fg={theme.error} wrapMode="word">
              {`Error: ${error()}`}
            </text>
          </Show>
        </box>
      </Show>
    </box>
  )
}
