export const NEXT_CONTENT_WIDTH = 132
export const NEXT_DOCK_WIDTH = 136

export function nextShellWidth(columns: number): number {
  const width = Math.max(1, Math.floor(columns))
  return Math.min(width, NEXT_DOCK_WIDTH)
}

export function nextShellLeft(columns: number): number {
  const width = Math.max(1, Math.floor(columns))
  return Math.max(0, Math.floor((width - nextShellWidth(width)) / 2))
}

export function nextContentInset(columns: number): number {
  return nextShellLeft(columns) + 2
}
