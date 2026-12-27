import { TextAttributes } from "@opentui/core"
import { useKeyboard } from "@opentui/solid"
import { createSignal, For, Show } from "solid-js"
import {
  BUDDY_DISABLED_MESSAGE,
  BUDDY_DISABLED_ROLE_HINT,
  BUDDY_MESSAGE_LIMIT,
  type BuddyTurn,
  buddyHandoffBrief,
  buddyVisualState,
} from "../buddy"
import { sanitizeTerminalText } from "../terminalText"
import { useDimensions, useLayout, useStore, useTheme, useTokens } from "./context"
import { compactHornbill, hornbill, packRows } from "./Logo"
import { Modal } from "./Modal"

const normalRows = packRows(hornbill)
const compactRows = packRows(compactHornbill)

/** Static pixel hornbill shared with the welcome mark; never animated or remote. */
export function BuddySprite(props: { compact?: boolean; style?: "minimal" | "sprite" }) {
  const theme = useTheme()
  const dimensions = useDimensions()
  const monochrome = () => theme.name === "mono" || process.env.NO_COLOR !== undefined
  const compact = () =>
    Boolean(props.compact) || props.style !== "sprite" || monochrome() || dimensions().width < 68
  const rows = () => (compact() ? compactRows : normalRows)
  const color = (pixel: string) => (monochrome() || pixel === "+" ? theme.text : theme.accent)
  return (
    <Show
      when={dimensions().width >= 22}
      fallback={
        <text fg={theme.accent} wrapMode="none">
          buddy
        </text>
      }
    >
      <box flexDirection="column" flexShrink={0}>
        <For each={rows()}>
          {(row) => (
            <box flexDirection="row" flexShrink={0} height={1}>
              <For each={row}>
                {({ top, bottom }) => {
                  const upper = top !== "."
                  const lower = bottom !== "."
                  const split = upper && lower && color(top) !== color(bottom)
                  return (
                    <text
                      width={1}
                      height={1}
                      flexShrink={0}
                      wrapMode="none"
                      fg={color(upper ? top : bottom)}
                      bg={split ? color(bottom) : undefined}
                    >
                      {upper ? (lower && !split ? "█" : "▀") : lower ? "▄" : " "}
                    </text>
                  )
                }}
              </For>
            </box>
          )}
        </For>
      </box>
    </Show>
  )
}

function BuddyTurnView(props: { turn: BuddyTurn }) {
  const theme = useTheme()
  return (
    <box flexDirection="column" gap={1} flexShrink={0}>
      <box flexDirection="column" flexShrink={0}>
        <text fg={theme.user} wrapMode="none">
          you
        </text>
        <text fg={theme.text} wrapMode="word">
          {props.turn.question}
        </text>
      </box>
      <box flexDirection="column" flexShrink={0}>
        <text fg={theme.assistant} wrapMode="word">
          {`buddy · ${props.turn.provider}/${props.turn.model} · read-only`}
        </text>
        <text fg={theme.text} wrapMode="word">
          {props.turn.reply}
        </text>
      </box>
    </box>
  )
}

export function BuddyDialog(props: {
  question?: string
  onClose: () => void
  onHandoff: (brief: string) => void
}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const layout = useLayout()
  const next = () => layout === "next"
  const tokens = useTokens()
  const status = () => store.buddyStatus()
  const [draft, setDraft] = createSignal(
    sanitizeTerminalText(props.question ?? "").slice(0, BUDDY_MESSAGE_LIMIT),
  )
  const ready = () => status().enabled && Boolean(store.session())
  const submitting = () => store.buddySubmitting()
  const canSend = () => ready() && !submitting()
  const turns = () => store.buddyTurns()
  const latest = () => turns()[turns().length - 1] ?? null
  const canHandoff = () => canSend() && Boolean(latest()?.handoffAvailable)
  const visual = () =>
    buddyVisualState({
      enabled: status().enabled,
      muted: status().muted,
      submitting: submitting(),
      error: Boolean(store.buddyError()),
      turns: turns().length,
    })
  const stateColor = () => {
    switch (visual().state) {
      case "thinking":
        return tokens.accent
      case "caution":
        return tokens.warning
      case "success":
        return tokens.success
      default:
        return tokens.textSecondary
    }
  }
  const showSprite = () => !next() || (dimensions().width >= 60 && dimensions().height >= 20)
  const compact = () => next() && (dimensions().width < 64 || dimensions().height < 24)

  const submit = async () => {
    if (!canSend()) return
    const accepted = await store.askBuddy(draft())
    if (accepted) setDraft("")
  }

  const handoff = () => {
    const turn = latest()
    if (!turn || !canHandoff()) return
    props.onHandoff(buddyHandoffBrief(turn.question, turn.reply))
  }

  useKeyboard((key) => {
    const current = store.dialog()
    if (current?.type !== "buddy") return
    if ((key.meta || key.option) && key.name.toLowerCase() === "h") {
      if (!canHandoff()) return
      key.stopPropagation()
      handoff()
    }
  })

  return (
    <Modal
      title="buddy · read-only companion"
      width={78}
      height={dimensions().height < 24 ? 18 : 24}
      onClose={props.onClose}
    >
      <box flexDirection="column" gap={compact() ? 0 : 1} width="100%" minHeight={0}>
        <box flexDirection="row" gap={2} alignItems="center" flexShrink={0}>
          <Show when={showSprite()}>
            <BuddySprite style={status().style} />
          </Show>
          <box flexDirection="column" flexGrow={1} minWidth={0}>
            <text fg={tokens.textPrimary} attributes={TextAttributes.BOLD} wrapMode="none">
              Buddy
            </text>
            <Show when={next()}>
              <text fg={stateColor()} wrapMode="none">
                {`${visual().symbol} ${visual().label}`}
              </text>
            </Show>
            <Show when={!compact()}>
              <text fg={theme.muted} wrapMode="word">
                A calm coding companion for second opinions. Advice only — the main agent makes
                changes.
              </text>
            </Show>
            <text fg={theme.accent} wrapMode="word">
              read-only · no file edits or tool calls
            </text>
          </box>
        </box>
        <Show when={!status().enabled}>
          <box flexDirection="column" gap={1} flexShrink={0}>
            <text fg={theme.warning} wrapMode="word">
              {BUDDY_DISABLED_MESSAGE}
            </text>
            <text fg={theme.muted} wrapMode="word">
              {BUDDY_DISABLED_ROLE_HINT}
            </text>
            <text fg={theme.dim} wrapMode="word">
              Buddy stays fully off until enabled. The main agent and composition are unchanged.
            </text>
          </box>
        </Show>
        <Show when={status().enabled && !store.session()}>
          <text fg={theme.warning} wrapMode="word">
            Open a session before asking Buddy.
          </text>
        </Show>
        <Show when={ready()}>
          <Show
            when={turns().length > 0}
            fallback={
              <Show when={!compact()}>
                <text fg={theme.muted} wrapMode="word">
                  Ask about alternatives, refactors, risks, or failures. Buddy sees only bounded
                  recent context and cannot inspect files or run tools.
                </text>
              </Show>
            }
          >
            <For each={turns()}>{(turn) => <BuddyTurnView turn={turn} />}</For>
          </Show>
          <Show when={store.buddyError()}>
            {(info) => (
              <box
                flexDirection="column"
                border={["left"]}
                borderColor={info().retryable ? theme.warning : theme.error}
                paddingLeft={1}
                flexShrink={0}
              >
                <text fg={info().retryable ? theme.warning : theme.error} wrapMode="word">
                  {info().message}
                </text>
                <Show when={info().retryable}>
                  <text fg={theme.muted} wrapMode="word">
                    Press Enter to retry; your question is kept.
                  </text>
                </Show>
              </box>
            )}
          </Show>
          <Show when={submitting()}>
            <text fg={theme.accent} wrapMode="none">
              Buddy is thinking (read-only)…
            </text>
          </Show>
          <input
            id="buddy-input"
            focused={canSend()}
            maxLength={BUDDY_MESSAGE_LIMIT}
            value={draft()}
            onInput={(value) => setDraft(value)}
            textColor={theme.text}
            backgroundColor={theme.panelAlt}
            focusedBackgroundColor={theme.panelAlt}
            placeholder="Ask Buddy for a read-only second opinion"
            onSubmit={submit}
          />
          <Show
            when={!compact()}
            fallback={
              <Show
                when={canHandoff()}
                fallback={
                  <text fg={theme.dim} wrapMode="none">
                    Enter ask · Esc close
                  </text>
                }
              >
                <text
                  fg={theme.accent}
                  wrapMode="none"
                  onMouseDown={(event) => {
                    event.stopPropagation()
                    if (event.button === 0) handoff()
                  }}
                >
                  Hand off to main agent · Alt+H
                </text>
              </Show>
            }
          >
            <box flexDirection="row" gap={2} flexWrap="wrap" flexShrink={0}>
              <text fg={theme.dim} wrapMode="none">
                {`Enter ask · Esc close${canHandoff() ? " · Alt+H hand off" : ""}`}
              </text>
              <Show when={canHandoff()}>
                <text
                  fg={theme.accent}
                  wrapMode="none"
                  onMouseDown={(event) => {
                    event.stopPropagation()
                    if (event.button === 0) handoff()
                  }}
                >
                  Hand off to main agent
                </text>
              </Show>
            </box>
          </Show>
        </Show>
      </box>
    </Modal>
  )
}
