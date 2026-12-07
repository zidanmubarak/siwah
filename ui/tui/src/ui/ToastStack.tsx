import { TextAttributes } from "@opentui/core"
import { For, Show } from "solid-js"
import { toastGeometry } from "../flow"
import { overlayBackground } from "../theme"
import { useDimensions, useStore, useTheme } from "./context"

const symbols = { success: "✓", info: "i", warning: "!", error: "×" } as const

export function ToastStack(props: { bottom?: number } = {}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const bounds = () =>
    toastGeometry(dimensions().width, dimensions().height, props.bottom ?? store.promptHeight() + 5)
  return (
    <Show when={store.toasts().length > 0 && bounds().height > 0 && bounds().width >= 7}>
      <scrollbox
        id="toast-stack"
        position="absolute"
        right={bounds().right}
        top={bounds().top}
        width={bounds().width}
        maxHeight={bounds().height}
        scrollX={false}
        stickyScroll
        stickyStart="bottom"
        scrollbarOptions={{ visible: false }}
        zIndex={40}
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
                width="100%"
                minWidth={0}
                backgroundColor={overlayBackground(theme, "panel")}
                paddingX={1}
                flexDirection="row"
                gap={1}
                minHeight={1}
              >
                <text
                  fg={color()}
                  attributes={TextAttributes.BOLD}
                  width={1}
                  flexShrink={0}
                  wrapMode="none"
                >
                  {symbols[toast.tone]}
                </text>
                <text fg={theme.text} wrapMode="word" flexGrow={1} minWidth={0}>
                  {toast.text}
                </text>
                <text
                  fg={theme.dim}
                  wrapMode="none"
                  width={1}
                  flexShrink={0}
                  onMouseDown={(event) => {
                    event.stopPropagation()
                    if (event.button === 0 && !store.dialog()) store.dismissToast(toast.id)
                  }}
                >
                  ×
                </text>
              </box>
            )
          }}
        </For>
      </scrollbox>
    </Show>
  )
}
