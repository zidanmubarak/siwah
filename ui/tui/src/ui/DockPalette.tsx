import { useKeyboard, usePaste } from "@opentui/solid"
import { createEffect, createMemo, createSignal, Show } from "solid-js"
import { bindingMatches, searchCommands } from "../commands"
import { loadTuiConfig } from "../config"
import { overlayBorderColor, overlayScrim, overlaySurface } from "../theme"
import { useDimensions, useLayout, useStore, useTheme } from "./context"
import { dockGeometry } from "./dock"
import { InlineMenu } from "./InlineMenu"

/** A modal keyboard scope without a full-screen visual backdrop. */
export function DockPalette(props: {
  bottom?: number
  left?: number
  width?: number
  onSelect: (value: string) => void
  onClose: () => void
}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const layout = useLayout()
  const next = () => layout === "next"
  const keybinds = loadTuiConfig().keybinds
  const [query, setQuery] = createSignal("")
  const [selected, setSelected] = createSignal(0)
  const items = createMemo(() =>
    searchCommands(
      query(),
      store.customCommands().map((command) => ({
        name: `/${command.name}`,
        description: command.description,
      })),
    ).map((command) => ({ label: command.name, detail: command.description, value: command.name })),
  )
  const dockBounds = () =>
    dockGeometry({
      columns: dimensions().width,
      lines: dimensions().height,
      bottom: props.bottom ?? store.promptHeight() + 4,
      left: props.left ?? 2,
      width: props.width ?? dimensions().width - 4,
      count: items().length,
      maxRows: 10,
    })
  const panelBounds = () => {
    const columns = Math.max(1, Math.floor(dimensions().width))
    const lines = Math.max(1, Math.floor(dimensions().height))
    const width = Math.max(20, Math.min(64, columns - 4))
    const rows = Math.max(1, Math.min(8, Math.max(1, items().length), Math.max(1, lines - 4)))
    const height = rows + 4
    const left = Math.max(0, Math.floor((columns - width) / 2))
    const top = Math.max(0, Math.floor((lines - height) / 2))
    return { left, top, width, height, rows }
  }
  const bounds = () => (next() ? panelBounds() : dockBounds())
  const ownsInput = () => store.dialog()?.type === "palette"
  const last = () => Math.max(0, items().length - 1)
  const updateQuery = (value: string) => {
    setQuery(value)
    setSelected(0)
  }
  createEffect(() => {
    const end = last()
    setSelected((value) => Math.min(value, end))
  })
  useKeyboard((key) => {
    if (!ownsInput()) return
    if (key.name === "escape" || bindingMatches(key, keybinds.cancel)) {
      key.stopPropagation()
      props.onClose()
      return
    }
    if (
      key.name === "up" ||
      key.name === "down" ||
      key.name === "pageup" ||
      key.name === "pagedown"
    ) {
      key.stopPropagation()
      const delta =
        key.name === "up"
          ? -1
          : key.name === "down"
            ? 1
            : key.name === "pageup"
              ? -bounds().rows
              : bounds().rows
      setSelected((value) => Math.max(0, Math.min(last(), value + delta)))
    } else if (key.name === "home" || key.name === "end") {
      key.stopPropagation()
      setSelected(key.name === "home" ? 0 : last())
    } else if (key.name === "return") {
      key.stopPropagation()
      const item = items()[selected()]
      if (item) props.onSelect(item.value)
    } else if (key.name === "backspace" || key.name === "delete") {
      key.stopPropagation()
      updateQuery(Array.from(query()).slice(0, -1).join(""))
    } else if (!key.ctrl && !key.meta) {
      const text = key.sequence ?? ""
      if (
        text &&
        Array.from(text).every((ch) => ch.charCodeAt(0) >= 32 && ch.charCodeAt(0) !== 127)
      ) {
        key.stopPropagation()
        updateQuery(query() + text)
      }
    }
  })
  usePaste((event) => {
    if (!ownsInput() || event.metadata?.kind === "binary") return
    event.preventDefault()
    event.stopPropagation()
    updateQuery(query() + new TextDecoder().decode(event.bytes).replace(/[\r\n]/g, " "))
  })
  const hint = () => {
    if (!next()) return "↑↓/wheel navigate · enter select · esc close"
    const columns = dimensions().width
    return columns >= 64 ? "↑↓ navigate · enter select · esc close" : "↑↓ · enter · esc close"
  }
  const scrim = () => (next() ? overlayScrim(theme) : undefined)
  const menu = (menuWidth: number, rows: number) => (
    <InlineMenu
      title="commands"
      search
      query={query()}
      items={items()}
      selected={selected()}
      maxRows={rows}
      chrome={next() ? 2 : dockBounds().chrome}
      width={menuWidth}
      hint={hint()}
      onMouseScroll={(direction, delta) => {
        if (!ownsInput()) return
        const step = Math.max(1, Math.abs(Math.round(delta)))
        const amount = direction === "up" ? -step : step
        setSelected((value) => Math.max(0, Math.min(last(), value + amount)))
      }}
      onSelect={(item) => {
        if (ownsInput()) props.onSelect(item.value)
      }}
    />
  )
  return (
    <Show when={next() || dockBounds().height > 0}>
      <Show when={scrim()}>
        {(color) => (
          <box
            position="absolute"
            left={0}
            top={0}
            width="100%"
            height="100%"
            zIndex={99}
            backgroundColor={color()}
            onMouseDown={(event) => event.stopPropagation()}
          />
        )}
      </Show>
      <Show
        when={next()}
        fallback={
          <box
            id="dock-palette"
            position="absolute"
            left={dockBounds().left}
            bottom={dockBounds().bottom}
            width={dockBounds().width}
            height={dockBounds().height}
            zIndex={100}
          >
            {menu(dockBounds().width, dockBounds().rows)}
          </box>
        }
      >
        <box
          id="dock-palette"
          position="absolute"
          left={panelBounds().left}
          top={panelBounds().top}
          width={panelBounds().width}
          height={panelBounds().height}
          zIndex={100}
          border
          borderStyle="rounded"
          borderColor={overlayBorderColor(theme)}
          backgroundColor={overlaySurface(theme, "panelAlt")}
          flexDirection="column"
          flexShrink={0}
        >
          {menu(panelBounds().width - 2, panelBounds().rows)}
        </box>
      </Show>
    </Show>
  )
}
