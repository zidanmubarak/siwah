/** Cell budgets shared by the two docked interaction panels. */
export function gateGeometry(columns: number, rows: number) {
  const terminalWidth = Math.max(1, Math.floor(columns))
  const terminalHeight = Math.max(1, Math.floor(rows))
  const margin = terminalWidth >= 24 ? 2 : 0
  const padding = terminalWidth >= 24 ? 2 : terminalWidth >= 8 ? 1 : 0
  const width = Math.max(1, terminalWidth - 2 * (margin + padding))
  return {
    margin,
    padding,
    width,
    wideHeader: width >= 50,
    previewRows: terminalHeight < 18 ? 1 : terminalHeight < 26 ? 2 : 4,
    optionRows: terminalHeight < 18 ? 2 : terminalHeight < 28 ? 3 : 5,
    questionRows: terminalHeight < 18 ? 2 : terminalHeight < 28 ? 4 : 7,
  }
}

/** Approximate word-wrapped row count for terminal text at a given cell width. */
export function wrappedRows(value: string, width: number): number {
  const rowWidth = Math.max(1, width)
  let rows = 0
  for (const line of value.split("\n")) {
    let lineRows = 1
    let used = 0
    for (const token of line.split(/\s+/).filter(Boolean)) {
      const size = Bun.stringWidth(token)
      if (used === 0) {
        if (size <= rowWidth) used = size
        else {
          lineRows += Math.floor((size - 1) / rowWidth)
          used = ((size - 1) % rowWidth) + 1
        }
      } else if (used + 1 + size <= rowWidth) {
        used += 1 + size
      } else {
        lineRows += 1
        if (size <= rowWidth) used = size
        else {
          lineRows += Math.floor((size - 1) / rowWidth)
          used = ((size - 1) % rowWidth) + 1
        }
      }
    }
    rows += lineRows
  }
  return rows
}

export function gateChoiceLabel(key: string, label: string, width: number): string {
  const short = key === "s" ? "session" : key === "a" ? "always" : key === "d" ? "deny" : label
  return width < 24 ? `[${key}] ${short}` : ` [${key}] ${label} `
}
