import { TextAttributes } from "@opentui/core"
import type { JSX } from "solid-js"
import { overlayBackground } from "../theme"
import { useTheme } from "./context"

export function SectionLabel(props: { children: JSX.Element }) {
  const theme = useTheme()
  return (
    <text fg={theme.accent} attributes={TextAttributes.BOLD} marginTop={1}>
      {props.children}
    </text>
  )
}

export function MetricRow(props: { label: string; value: string | number; emphasis?: boolean }) {
  const theme = useTheme()
  return (
    <box flexDirection="row" justifyContent="space-between" gap={2} width="100%" minHeight={1}>
      <text fg={theme.muted} wrapMode="word" flexShrink={1} minWidth={0}>
        {props.label}
      </text>
      <text
        fg={props.emphasis ? theme.accent : theme.text}
        wrapMode="word"
        flexShrink={1}
        minWidth={0}
      >
        {String(props.value)}
      </text>
    </box>
  )
}

export function Notice(props: { children: JSX.Element; warning?: boolean }) {
  const theme = useTheme()
  return (
    <box
      backgroundColor={overlayBackground(theme, "panelAlt")}
      border={props.warning ? ["left"] : []}
      borderColor={theme.warning}
      paddingX={1}
      paddingY={0}
      flexDirection="column"
      width="100%"
    >
      {props.children}
    </box>
  )
}
