/** Shell command checks: catastrophic denial and literal secret-path operands. */

import { basename, isAbsolute, resolve } from "node:path";
import { redactSecrets } from "./redact.ts";

const DESTRUCTIVE_PROGRAMS = new Set([
	"shutdown",
	"reboot",
	"halt",
	"poweroff",
	"mkfs",
	"mkfs.ext4",
	"mkfs.xfs",
	"mkfs.btrfs",
	"mkfs.fat",
	"mkfs.vfat",
]);
const SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh", "cmd", "cmd.exe", "powershell", "pwsh", "pwsh.exe"]);

function programName(token: string): string {
	return basename(token).toLowerCase();
}

function isRootTarget(token: string): boolean {
	const cleaned = token.replace(/^['"]|['"]$/gu, "").toLowerCase();
	if (cleaned === "/" || cleaned === "/*" || cleaned === "~" || cleaned === "~/*") return true;
	const withoutTrailing = cleaned.replace(/[\\/]+$/u, "");
	if (/^[a-z]:$/u.test(withoutTrailing)) return true;
	if (/^[a-z]:[\\/]\*$/u.test(cleaned)) return true;
	const expanded = withoutTrailing.replace(/^\$\{([^}]+)\}$/u, "$$$1");
	if (expanded === "$home" || expanded === "%userprofile%" || expanded === "$env:userprofile") {
		return true;
	}
	return false;
}

function stripQuotes(token: string): string {
	return token.replace(/^['"]|['"]$/gu, "");
}

/** A small quote-aware splitter; it never evaluates substitutions or globs. */
export function splitCommandSegments(command: string): string[][] {
	const normalized = command.replace(/\r/gu, "\n");
	const segments: string[][] = [];
	let current: string[] = [];
	let token = "";
	let quote: "'" | '"' | undefined;
	const pushToken = () => {
		if (token.length > 0) {
			current.push(stripQuotes(token));
			token = "";
		}
	};
	const pushSegment = () => {
		pushToken();
		if (current.length > 0) segments.push(current);
		current = [];
	};
	for (let index = 0; index < normalized.length; index++) {
		const char = normalized[index];
		const next = normalized[index + 1];
		if (quote) {
			if (char === quote) quote = undefined;
			else token += char;
			continue;
		}
		if (char === "'" || char === '"') {
			quote = char;
			token += char;
			continue;
		}
		if (char === "\\" && next) {
			token += char + next;
			index++;
			continue;
		}
		if (char === "\n" || char === ";" || char === "|" || char === "&") {
			pushSegment();
			if ((char === "|" || char === "&") && next === char) index++;
			continue;
		}
		if (/\s/u.test(char)) {
			pushToken();
			continue;
		}
		token += char;
	}
	pushSegment();
	return segments;
}

/** True for commands that target a filesystem root, a raw disk, or system shutdown. */
export function isCatastrophicCommand(command: string): boolean {
	const compact = command.replace(/\s/gu, "").toLowerCase();
	if (compact.includes(":(){:|:&};:")) return true;

	for (const tokens of splitCommandSegments(command)) {
		if (tokens.length === 0) continue;
		const program = programName(tokens[0]);
		const args = tokens.slice(1);
		const lowered = args.map((arg) => arg.toLowerCase());

		if (DESTRUCTIVE_PROGRAMS.has(program)) return true;
		if (program.startsWith("mkfs.")) return true;

		if (SHELLS.has(program)) {
			for (let index = 0; index < lowered.length; index++) {
				const arg = lowered[index];
				if (arg === "/c" || (arg.startsWith("-") && arg.includes("c"))) {
					const inner = args.slice(index + 1).join(" ");
					if (inner && isCatastrophicCommand(inner)) return true;
				}
			}
		}

		if (program === "dd") {
			const hasInput = lowered.some((arg) => arg.startsWith("if="));
			const hasRawOutput = lowered.some((arg) => arg.startsWith("of=/dev/") || arg.startsWith("of=\\\\.\\"));
			if (hasInput && hasRawOutput) return true;
		}

		if (program === "format" && lowered.some((arg) => /^[a-z]:/u.test(arg))) return true;

		const recursive =
			lowered.some((arg) => arg.startsWith("-") && (arg.includes("r") || arg.includes("recurse"))) ||
			lowered.includes("/s") ||
			lowered.includes("-recurse");
		if (!recursive) continue;
		const targets = args.filter((arg) => !arg.startsWith("-") && !/^\/[a-z]$/iu.test(arg));
		if (targets.some((target) => isRootTarget(target))) return true;
	}
	return false;
}

/**
 * Return the first literal operand that names a secret-like path. This is a
 * best-effort check, not a shell parser or an OS sandbox.
 */
export function findSecretCommandOperand(
	command: string,
	cwd: string,
	isSecret: (path: string) => boolean,
): string | undefined {
	for (const tokens of splitCommandSegments(command)) {
		if (tokens.length === 0) continue;
		for (const raw of tokens.slice(1)) {
			let token = raw;
			if (token.startsWith("-") && token.includes("=")) token = token.slice(token.indexOf("=") + 1);
			token = token.replace(/^\d*[<>]+/u, "").replace(/^['"]|['"]$/gu, "");
			if (!token || token === "-" || token.startsWith("-")) continue;
			const candidates = [token];
			const colon = token.lastIndexOf(":");
			if (colon > 0 && !/^[a-zA-Z]:[/]/u.test(token)) candidates.push(token.slice(colon + 1));
			for (const value of candidates) {
				const candidate = isAbsolute(value) ? value : resolve(cwd, value);
				if (isSecret(candidate)) return redactSecrets(raw);
			}
		}
	}
	return undefined;
}

const READ_ONLY_PROGRAMS = new Set([
	"ls",
	"cat",
	"head",
	"tail",
	"grep",
	"rg",
	"find",
	"pwd",
	"echo",
	"wc",
	"file",
	"stat",
	"du",
	"tree",
	"sort",
	"uniq",
	"cut",
	"tr",
	"diff",
	"cmp",
	"date",
	"which",
	"where",
]);

const READ_ONLY_GIT = new Set([
	"status",
	"diff",
	"log",
	"show",
	"rev-parse",
	"ls-files",
	"grep",
	"blame",
	"describe",
	"branch",
	"tag",
	"remote",
]);

/** True only for shell commands that cannot modify the workspace or run other programs. */
export function isReadOnlyCommand(command: string): boolean {
	if (command.includes("$") || command.includes("`") || command.includes(">") || command.includes("<")) {
		return false;
	}
	const segments = splitCommandSegments(command);
	if (segments.length === 0) return false;
	for (const tokens of segments) {
		const program = programName(tokens[0]);
		const args = tokens.slice(1).map((token) => token.toLowerCase());
		if (program === "git") {
			const subcommand = args[0];
			if (!subcommand || !READ_ONLY_GIT.has(subcommand)) return false;
			if (args.some((arg) => arg === "--ext-diff" || arg.startsWith("--output"))) return false;
			if (subcommand === "branch") {
				const allowed = new Set(["-a", "-r", "-v", "-vv", "--all", "--remotes", "--verbose", "--list"]);
				if (args.slice(1).some((arg) => !allowed.has(arg))) return false;
			}
			if (subcommand === "tag" || subcommand === "remote") {
				const allowed = new Set(["-l", "--list", "-v", "--verbose"]);
				if (args.slice(1).some((arg) => !allowed.has(arg))) return false;
			}
			continue;
		}
		if (!READ_ONLY_PROGRAMS.has(program)) return false;
		if (
			program === "find" &&
			args.some((arg) => ["-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls"].includes(arg))
		) {
			return false;
		}
		if (program === "rg" && args.some((arg) => arg === "--pre" || arg === "--pre-glob")) return false;
		if (program === "sort" && args.some((arg) => arg === "-o" || arg.startsWith("--output"))) return false;
		if (program === "uniq" && args.filter((arg) => !arg.startsWith("-")).length > 1) return false;
	}
	return true;
}

/** Return the first literal operand that leaves the workspace through a symlink or junction. */
export function findEscapingWorkspaceOperand(
	command: string,
	cwd: string,
	isEscaping: (path: string) => boolean,
): string | undefined {
	for (const tokens of splitCommandSegments(command)) {
		if (tokens.length === 0) continue;
		for (const raw of tokens.slice(1)) {
			let token = raw;
			if (token.startsWith("-") && token.includes("=")) token = token.slice(token.indexOf("=") + 1);
			token = token.replace(/^\d*[<>]+/u, "").replace(/^['"]|['"]$/gu, "");
			if (!token || token === "-" || token.startsWith("-")) continue;
			const candidates = [token];
			const colon = token.lastIndexOf(":");
			if (colon > 0 && !/^[a-zA-Z]:[/]/u.test(token)) candidates.push(token.slice(colon + 1));
			for (const value of candidates) {
				const candidate = isAbsolute(value) ? value : resolve(cwd, value);
				if (isEscaping(candidate)) return redactSecrets(raw);
			}
		}
	}
	return undefined;
}
