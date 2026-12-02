import { backgroundAnsi, foregroundAnsi, isAppleTerminalSession } from "@zidanmubarak/siwah-tui";
import { theme } from "../modes/interactive/theme/theme.ts";

const RESET = "\x1b[0m";

// The siwah Hornbill from the 1.x mark. Each pair of text rows is one terminal
// row; X is the body, + is the bill.
const HORNBILL = [
	".......XXX.....",
	"......XXXXX++..",
	".....XXXX+++++.",
	".....XX.X++++++",
	"....XXXXX....++",
	"...XXXXXX......",
	"..XXXXXXX......",
	".XXXXXXX.......",
	"XXXX.XX........",
	"XX...XXX.......",
];

const COMPACT_HORNBILL = ["....XX....", "...XXX+++.", "...X.X++++", "..XXXX....", ".XXXXX....", "XX..XX...."];

function renderLogo(pixels: readonly string[]): string[] {
	const mode = theme.getColorMode();
	const noColor = theme.noColor;
	const lines: string[] = [];
	const color = (pixel: string) => (pixel === "+" ? theme.colors.text : theme.colors.accent);
	const paint = (top: string, bottom: string): string => {
		const upper = top !== ".";
		const lower = bottom !== ".";
		if (!upper && !lower) return " ";
		const topColor = color(top);
		const bottomColor = color(bottom);
		if (noColor) {
			if (upper && lower) return "█";
			return upper ? "▀" : "▄";
		}
		if (upper && lower && top !== bottom) {
			return `${foregroundAnsi(topColor, mode)}${backgroundAnsi(bottomColor, mode)}▀${RESET}`;
		}
		const chosen = upper ? topColor : bottomColor;
		return `${foregroundAnsi(chosen, mode)}${upper && lower ? "█" : upper ? "▀" : "▄"}${RESET}`;
	};

	for (let row = 0; row < pixels.length; row += 2) {
		let line = "";
		for (let column = 0; column < pixels[row].length; column++) {
			line += paint(pixels[row][column], pixels[row + 1][column]);
		}
		lines.push(line.replace(/ +$/u, ""));
	}
	return lines;
}

/** The siwah Hornbill logo, or the compact version for the startup header. */
export function siwahLogoLines(compact = false): string[] {
	return renderLogo(compact ? COMPACT_HORNBILL : HORNBILL);
}

/** Whether the terminal can render the half-block logo. */
export function supportsSiwahLogo(): boolean {
	return !isAppleTerminalSession() && supportsUnicode();
}

/** Text fallback for terminals without half-block or UTF-8 support. */
export function siwahWordmark(): string {
	return theme.fg("accent", "siwah");
}

/** Whether the terminal locale and environment should receive UTF-8 box drawing. */
export function supportsUnicode(): boolean {
	if (process.env.SIWAH_ASCII === "1" || process.env.TERM === "dumb") return false;
	const locale = process.env.LC_ALL ?? process.env.LC_CTYPE ?? process.env.LANG;
	if (locale && /^(c|posix)$/iu.test(locale.trim())) return false;
	if (locale && !/utf-?8/iu.test(locale)) return false;
	return true;
}
