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

export function gateChoiceLabel(key: string, label: string, width: number): string {
  const short = key === "s" ? "session" : key === "a" ? "always" : key === "d" ? "deny" : label
  return width < 24 ? `[${key}] ${short}` : ` [${key}] ${label} `
}
