import { TextAttributes } from "@opentui/core"
import { For, Show } from "solid-js"
import { buddyVisualState } from "../buddy"
import { clipCells } from "../util"
import { useDimensions, useStore, useTheme, useTokens } from "./context"
import { Logo } from "./Logo"
import { welcomeGeometry, welcomeSetup } from "./welcomeLayout"

/** A quiet, optional release notice; never shows a fake version. */
export function UpdateNotice(props: { spaced?: boolean } = {}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const update = () => store.updateStatus()
  const version = () => update()?.latest?.trim().replace(/^[vV]/, "")

  return (
    <Show when={update()?.available}>
      <box
        flexDirection="row"
        alignItems="center"
        justifyContent="center"
        alignSelf="center"
        flexShrink={0}
        marginTop={props.spaced ? 1 : 0}
        gap={1}
        maxWidth="100%"
      >
        <text
          fg={theme.accent}
          bg={theme.selection}
          attributes={TextAttributes.BOLD}
          wrapMode="none"
          flexShrink={0}
          onMouseDown={(event) => {
            event.stopPropagation()
            if (event.button === 0 && !store.dialog()) void store.applyUpdate()
          }}
        >
          {" /update "}
        </text>
        <Show when={dimensions().width >= 44}>
          <text fg={theme.muted} wrapMode="none" flexShrink={0}>
            New version available
          </text>
        </Show>
        <Show when={version()}>
          <text fg={theme.text} wrapMode="none" minWidth={0}>
            {`v${version()}`}
          </text>
        </Show>
      </box>
    </Show>
  )
}

/** Up to three static shortcuts inside the welcome body; hidden when space is short. */
function WelcomeHints() {
  const store = useStore()
  const tokens = useTokens()
  const dimensions = useDimensions()
  const geometry = () => welcomeGeometry(dimensions().width, dimensions().height)
  const hints = [
    ["/help", "commands"],
    ["/tasks", "activity"],
    ["/review", "changes"],
  ] as const
  return (
    <Show when={geometry().showExtras && !store.runtimeError()}>
      <box
        flexDirection="row"
        flexWrap="wrap"
        justifyContent="center"
        gap={2}
        paddingX={2}
        width="100%"
        flexShrink={0}
      >
        <For each={hints}>
          {([command, label]) => (
            <text wrapMode="none">
              <span style={{ fg: tokens.accent }}>{command}</span>
              <span style={{ fg: tokens.textTertiary }}>{` ${label}`}</span>
            </text>
          )}
        </For>
      </box>
    </Show>
  )
}

export function Welcome(props: { animated?: boolean; zen?: boolean; next?: boolean } = {}) {
  const store = useStore()
  const theme = useTheme()
  const tokens = useTokens()
  const dimensions = useDimensions()
  const geometry = () => welcomeGeometry(dimensions().width, dimensions().height)
  const compact = () => geometry().compact || Boolean(store.permission())
  const action = () => {
    if (store.runtimeError()) return null
    return welcomeSetup(
      store.currentModel(),
      store.auth()?.providers ?? null,
      store.projectSessions().length > 0,
    )
  }
  const buddy = () => {
    const status = store.buddyStatus()
    return status.enabled && status.visible && geometry().showExtras && !store.runtimeError()
  }
  const buddyVisual = () =>
    buddyVisualState({
      enabled: store.buddyStatus().enabled,
      muted: store.buddyStatus().muted,
      submitting: store.buddySubmitting(),
      error: Boolean(store.buddyError()),
      turns: store.buddyTurns().length,
    })
  const meta = () => {
    if (!props.next || !geometry().showMeta || store.runtimeError()) return ""
    const version = store.meta()?.version?.trim()
    if (!version) return ""
    return clipCells(version.startsWith("v") ? version : `v${version}`, geometry().width)
  }

  return (
    <box
      flexGrow={props.zen ? 0 : 1}
      flexShrink={1}
      flexDirection="column"
      alignItems="center"
      justifyContent="center"
      paddingX={2}
      paddingTop={props.zen || compact() ? 0 : 2}
      paddingBottom={props.zen ? geometry().padding : compact() ? 0 : 1}
      gap={compact() ? 0 : 1}
      minHeight={0}
      overflow="hidden"
    >
      <Logo
        compact={compact()}
        animated={props.animated}
        vertical={props.zen}
        hideMark={props.zen && !geometry().showMark}
        uppercase={props.next}
      />
      <Show when={meta()}>
        <text fg={tokens.textTertiary} wrapMode="none">
          {meta()}
        </text>
      </Show>
      <Show when={action()}>
        {(item) => (
          <box
            flexDirection="row"
            gap={1}
            onMouseDown={(event) => {
              event.stopPropagation()
              if (event.button === 0 && !store.dialog()) store.openDialog({ type: item().type })
            }}
          >
            <text fg={theme.accent} wrapMode="none">
              {item().command}
            </text>
            <text fg={theme.muted} wrapMode="none">
              {item().label}
            </text>
          </box>
        )}
      </Show>

      <Show when={buddy()}>
        <box
          flexDirection="row"
          alignItems="center"
          gap={1}
          onMouseDown={(event) => {
            event.stopPropagation()
            if (event.button === 0 && !store.dialog()) store.openDialog({ type: "buddy" })
          }}
        >
          <text fg={theme.accent} wrapMode="none">
            /buddy
          </text>
          <text fg={theme.muted} wrapMode="none">
            read-only companion
          </text>
          <Show when={props.next}>
            <text fg={tokens.textSecondary} wrapMode="none">
              {`${buddyVisual().symbol} ${buddyVisual().label}`}
            </text>
          </Show>
        </box>
      </Show>

      <Show when={props.next}>
        <WelcomeHints />
      </Show>

      <Show when={!props.zen}>
        <UpdateNotice />
      </Show>

      <Show when={store.runtimeError()}>
        <box
          marginTop={1}
          border={["left"]}
          borderColor={theme.error}
          paddingLeft={1}
          flexDirection="column"
          maxWidth={geometry().width}
        >
          <text fg={theme.error} attributes={TextAttributes.BOLD}>
            daemon unavailable
          </text>
          <text fg={theme.muted} wrapMode="word">
            {store.runtimeError()}
          </text>
          <text fg={theme.dim} wrapMode="word">
            Start `siwah serve` in another terminal, then restart this TUI. Headless: `siwah run
            "..." --ui plain`.
          </text>
        </box>
      </Show>
    </box>
  )
}
