/** Pure permission policy: paths/secrets/commands first, then rules, then mode defaults. */

import { basename, isAbsolute, relative, resolve } from "node:path";
import {
	findEscapingWorkspaceOperand,
	findSecretCommandOperand,
	isCatastrophicCommand,
	isReadOnlyCommand,
} from "./command.ts";
import { matchGlob } from "./glob.ts";
import type { PathGuard } from "./path-guard.ts";
import type {
	PermissionDecision,
	PermissionDecisionResult,
	PermissionKind,
	PermissionMode,
	PermissionRule,
	PermissionsConfig,
	ReadOnlyPolicy,
} from "./types.ts";

const READ_TOOLS = new Set(["read", "grep", "find", "ls", "todo", "ask_user", "tool_search"]);
const WRITE_TOOLS = new Set(["write", "edit"]);
const BASH_TOOLS = new Set(["bash", "powershell"]);
const PATH_KEYS = /^(?:path|file|filepath|file_path|cwd|dir|directory|target|source|destination|output)$/iu;
const WRITE_KEYS = /(?:write|edit|delete|remove|create|move|copy|dest|target|output)/iu;

function asString(value: unknown): string | undefined {
	return typeof value === "string" && value.length > 0 ? value : undefined;
}

function isSecretPattern(value: string): boolean {
	const lower = value.toLowerCase();
	return (
		lower.includes(".env") ||
		lower.includes(".ssh") ||
		lower.includes(".aws") ||
		lower.includes("gcloud") ||
		lower.includes("credentials") ||
		lower.includes("id_rsa") ||
		lower.includes("id_ed25519") ||
		lower.includes("mcp-auth")
	);
}

function toolKind(toolName: string): PermissionKind {
	if (READ_TOOLS.has(toolName)) return "read";
	if (WRITE_TOOLS.has(toolName)) return "write";
	if (BASH_TOOLS.has(toolName)) return "bash";
	return "user";
}

function collectPathValues(
	toolName: string,
	input: Record<string, unknown>,
	kind: PermissionKind,
): Array<{ value: string; write: boolean }> {
	const collected: Array<{ value: string; write: boolean }> = [];
	const add = (value: unknown, write: boolean) => {
		const path = asString(value);
		if (path && !path.includes("\0")) collected.push({ value: path, write });
	};

	if (toolName === "read" || toolName === "grep" || toolName === "find" || toolName === "ls") {
		add(input.path, false);
		return collected;
	}
	if (toolName === "write" || toolName === "edit") {
		add(input.path, true);
		return collected;
	}
	if (toolName === "bash" || toolName === "powershell") return collected;

	const walk = (value: unknown, key: string | undefined, depth: number) => {
		if (depth > 6 || value === null || value === undefined) return;
		if (typeof value === "string") {
			if (key && PATH_KEYS.test(key)) add(value, kind === "write" || WRITE_KEYS.test(key));
			return;
		}
		if (Array.isArray(value)) {
			for (const entry of value) walk(entry, key, depth + 1);
			return;
		}
		if (typeof value === "object") {
			for (const [childKey, child] of Object.entries(value)) walk(child, childKey, depth + 1);
		}
	};
	walk(input, undefined, 0);
	return collected;
}

function ruleMatches(
	rule: PermissionRule,
	toolName: string,
	input: Record<string, unknown>,
	kind: PermissionKind,
	cwd: string,
): boolean {
	if (rule.tool && !matchGlob(toolName, rule.tool, true)) return false;
	if (rule.path) {
		const paths = collectPathValues(toolName, input, kind);
		if (paths.length === 0) return false;
		const caseInsensitive = process.platform === "win32";
		const matches = paths.some(({ value }) => {
			const absolute = isAbsolute(value) ? resolve(value) : resolve(cwd, value);
			const workspaceRelative = relative(cwd, absolute).replace(/\\/gu, "/");
			return (
				matchGlob(absolute.replace(/\\/gu, "/"), rule.path!, caseInsensitive) ||
				matchGlob(workspaceRelative, rule.path!, caseInsensitive) ||
				matchGlob(basename(absolute), rule.path!, caseInsensitive)
			);
		});
		if (!matches) return false;
	}
	if (rule.command) {
		const command = asString(input.command);
		if (!command || !matchGlob(command, rule.command, process.platform === "win32")) return false;
	}
	return true;
}

function defaultDecision(kind: PermissionKind, mode: PermissionMode): PermissionDecision {
	if (kind === "read") return "allow";
	if (kind === "write") return mode === "auto-edit" || mode === "yolo" ? "allow" : "ask";
	return mode === "yolo" ? "allow" : "ask";
}

function approvalKey(toolName: string, input: Record<string, unknown>): string {
	const path = asString(input.path) ?? asString(input.file) ?? asString(input.filePath);
	const command = asString(input.command);
	return `${toolName}:${path ?? command ?? ""}`;
}

export function evaluatePermission(
	request: { toolName: string; input: Record<string, unknown>; cwd: string },
	config: PermissionsConfig,
	guard: PathGuard,
	sessionApprovals: ReadonlySet<string>,
	readOnly?: ReadOnlyPolicy,
): PermissionDecisionResult {
	const kind = toolKind(request.toolName);
	const key = approvalKey(request.toolName, request.input);

	for (const { value, write } of collectPathValues(request.toolName, request.input, kind)) {
		const check = guard.check(value, write);
		if (!check.allowed) {
			return { decision: "deny", kind, key, reason: check.reason ?? `Blocked path: ${value}` };
		}
	}
	if (request.toolName === "grep" || request.toolName === "find") {
		// grep's pattern is content, not a path; only its file glob can name a secret.
		const pattern =
			request.toolName === "grep"
				? asString(request.input.glob)
				: (asString(request.input.glob) ?? asString(request.input.pattern));
		if (pattern && isSecretPattern(pattern)) {
			return { decision: "deny", kind, key, reason: `Search pattern targets a secret-like path: ${pattern}` };
		}
	}

	const command = asString(request.input.command);
	if (command) {
		if (isCatastrophicCommand(command)) {
			return { decision: "deny", kind, key, reason: "Blocked catastrophic command" };
		}
		const secret = findSecretCommandOperand(command, request.cwd, (path) => guard.isSecret(path));
		if (secret) {
			return {
				decision: "deny",
				kind,
				key,
				reason: `Blocked command operand targeting a secret-like path: ${secret}`,
			};
		}
		const escaping = findEscapingWorkspaceOperand(command, request.cwd, (path) => guard.isEscapingWorkspace(path));
		if (escaping) {
			return {
				decision: "deny",
				kind,
				key,
				reason: `Blocked shell operand escaping the workspace through a link: ${escaping}`,
			};
		}
	}

	if (readOnly) {
		if (kind === "read") return { decision: "allow", kind, key };
		if (kind === "write") {
			return { decision: "deny", kind, key, reason: "Plan mode is read-only: file changes are disabled." };
		}
		if (kind === "bash") {
			if (command && isReadOnlyCommand(command)) return { decision: "allow", kind, key };
			return {
				decision: "deny",
				kind,
				key,
				reason: "Plan mode is read-only: this shell command is not allowlisted.",
			};
		}
		if (readOnly.allowedTools.has(request.toolName)) return { decision: "allow", kind, key };
		return { decision: "deny", kind, key, reason: `Plan mode is read-only: ${request.toolName} is disabled.` };
	}

	for (let index = config.rules.length - 1; index >= 0; index--) {
		const rule = config.rules[index];
		if (ruleMatches(rule, request.toolName, request.input, kind, request.cwd)) {
			return { decision: rule.decision, kind, key };
		}
	}

	if (sessionApprovals.has(key) || sessionApprovals.has(`${request.toolName}:*`)) {
		return { decision: "allow", kind, key };
	}

	return { decision: defaultDecision(kind, config.mode), kind, key };
}
