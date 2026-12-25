import { TextAttributes } from "@opentui/core"
import { Show } from "solid-js"
import { useDimensions, useStore, useTheme } from "./context"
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

export function Welcome(props: { animated?: boolean; zen?: boolean } = {}) {
  const store = useStore()
  const theme = useTheme()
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
      />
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
