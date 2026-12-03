import { For, Show } from "solid-js"
import { overlayBackground } from "../theme"

import { useDimensions, useStore, useTheme } from "./context"

export function ToastStack(props: { bottom?: number } = {}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()

  return (
    <Show when={store.toasts().length > 0}>
      <scrollbox
        position="absolute"
        right={2}
        top={3}
        width={Math.min(52, dimensions().width - 4)}
        maxHeight={Math.max(
          1,
          dimensions().height - (props.bottom ?? store.promptHeight() + 5) - 3,
        )}
        scrollX={false}
        stickyScroll
        stickyStart="bottom"
        scrollbarOptions={{ visible: false }}
        zIndex={80}
        contentOptions={{ gap: 1 }}
      >
        <For each={store.toasts()}>
          {(toast) => {
            const color = () =>
              toast.tone === "error"
                ? theme.error
                : toast.tone === "warning"
                  ? theme.warning
                  : toast.tone === "success"
                    ? theme.success
                    : theme.accent
            return (
              <box
                id={`toast-${toast.id}`}
                border={["left"]}
                borderColor={color()}
                backgroundColor={overlayBackground(theme, "panel")}
                paddingX={2}
                flexDirection="row"
                gap={1}
                minHeight={1}
              >
                <text fg={theme.text} wrapMode="word" flexGrow={1} minWidth={0}>
                  {toast.text}
                </text>
                <text
                  fg={theme.dim}
                  wrapMode="none"
                  onMouseDown={(event) => {
                    event.stopPropagation()
                    store.toasts((current) => current.filter((item) => item.id !== toast.id))
                  }}
                >
                  {"×"}
                </text>
              </box>
            )
          }}
        </For>
      </scrollbox>
    </Show>
  )
}
