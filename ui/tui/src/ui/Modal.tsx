import { type ScrollBoxRenderable, TextAttributes } from "@opentui/core"
import { useKeyboard } from "@opentui/solid"
import { createMemo, type JSX, Show } from "solid-js"
import { overlayBorderColor, overlayScrim, overlaySurface } from "../theme"
import { clipCells } from "../util"

import { useDimensions, useLayout, useStore, useTheme } from "./context"
import { floatBounds } from "./float"

export function Modal(props: {
  title: string
  children: JSX.Element
  width?: number
  height?: number
  scrollable?: boolean
  escapeCloses?: boolean
  onDismiss?: () => void
  onClose?: () => void
}) {
  const theme = useTheme()
  const store = useStore()
  const layout = useLayout()
  const next = () => layout === "next"
  const dimensions = useDimensions()
  const bounds = createMemo(() =>
    floatBounds(
      dimensions().width,
      dimensions().height,
      props.width ?? (next() ? 72 : 76),
      (props.height ?? 22) + 2,
    ),
  )
  const dismissible = () =>
    props.escapeCloses !== false || Boolean(props.onDismiss) || Boolean(props.onClose)
  const dismiss = () => (props.onClose ?? props.onDismiss ?? (() => store.closeDialog()))()
  const showClose = () => dismissible() && bounds().width >= 16
  let body: ScrollBoxRenderable | undefined
  useKeyboard((key) => {
    if (!store.dialog()) return
    if (key.name === "escape" && props.escapeCloses !== false) {
      key.stopPropagation()
      dismiss()
    } else if (props.scrollable !== false && (key.name === "pageup" || key.name === "pagedown")) {
      key.stopPropagation()
      body?.scrollBy(
        (key.name === "pageup" ? -1 : 1) *
          Math.max(1, (body?.verticalScrollBar.viewportSize ?? 8) - 1),
      )
    }
  })

  return (
    <>
      <box
        position="absolute"
        left={0}
        top={0}
        width="100%"
        height="100%"
        zIndex={99}
        onMouseDown={(event) => event.stopPropagation()}
        backgroundColor={next() ? overlayScrim(theme) : overlaySurface(theme, "background")}
      />
      <box
        position="absolute"
        id="zen-float"
        left={bounds().left}
        top={bounds().top}
        width={bounds().width}
        height={bounds().height}
        zIndex={100}
        border
        borderStyle="rounded"
        borderColor={overlayBorderColor(theme)}
        backgroundColor={overlaySurface(theme, next() ? "panelAlt" : "panel")}
        flexDirection="column"
        paddingX={bounds().paddingX}
      >
        <box
          flexDirection="row"
          height={Math.min(2, bounds().height)}
          flexShrink={0}
          justifyContent="space-between"
        >
          <text
            fg={theme.text}
            attributes={TextAttributes.BOLD}
            flexGrow={1}
            minWidth={0}
            wrapMode="none"
          >
            {clipCells(props.title, Math.max(1, bounds().contentWidth - (showClose() ? 6 : 0)))}
          </text>
          <Show when={showClose()}>
            <text
              fg={theme.muted}
              width={5}
              flexShrink={0}
              wrapMode="none"
              onMouseDown={(event) => {
                event.stopPropagation()
                if (event.button === 0) dismiss()
              }}
            >
              {"esc ×"}
            </text>
          </Show>
        </box>
        <scrollbox
          id="dialog-body"
          ref={(node) => {
            body = node
          }}
          flexGrow={1}
          minHeight={0}
          width="100%"
          scrollX={false}
          scrollbarOptions={{ visible: false }}
          scrollY={props.scrollable !== false}
        >
          {props.children}
        </scrollbox>
      </box>
    </>
  )
}
