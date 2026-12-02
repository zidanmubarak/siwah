/** siwah recovery extension: shadow checkpoints, selected undo, and the verifier loop. */

import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { getAgentDir } from "../../config.ts";
import type { ExtensionAPI, ExtensionContext, ExtensionFactory } from "../../core/extensions/types.ts";
import { isCatastrophicCommand } from "../permissions/command.ts";
import { authorizeSiwahToolCall } from "../permissions/controller.ts";
import { redactSecrets } from "../permissions/redact.ts";
import { CheckpointManager, type CheckpointRecord } from "./checkpoints.ts";
import { SelectedUndo, UndoConflict, UndoUnavailable } from "./selected-undo.ts";
import { hasPreExistingFailures, newFailures, Verifier, type VerifyReport } from "./verify.ts";

const runFile = promisify(execFile);
const VERIFY_STATUS_KEY = "siwah-verify";
const DESTRUCTIVE_COMMANDS = [
	"rm -rf",
	"rm -r",
	"git clean -f",
	"git reset --hard",
	"git push --force",
	"git push -f",
	"del /s",
	"rd /s",
	"remove-item -recurse",
	"truncate -s 0",
];

const FILE_CHANGING_TOOLS = new Set(["write", "edit"]);
const WORKSPACE_CHANGING_TOOLS = new Set(["write", "edit", "bash", "powershell", "task"]);

interface SessionState {
	sessionId: string;
	cwd: string;
	checkpoints: CheckpointManager | null;
	/** undefined means not created yet; null means disabled by flag. */
	verifier: Verifier | null | undefined;
	runInitialized: boolean;
	runDirty: boolean;
	baseline: VerifyReport | null;
	repairAttempts: number;
	preExistingNudged: boolean;
}

function isRiskyCommand(command: string): boolean {
	const normalized = command.toLowerCase().replace(/\s+/gu, " ");
	return isCatastrophicCommand(command) || DESTRUCTIVE_COMMANDS.some((pattern) => normalized.includes(pattern));
}

function textOfMessage(message: unknown): string {
	if (!message || typeof message !== "object" || !("content" in message)) return "";
	const content = (message as { content?: unknown }).content;
	if (typeof content === "string") return content;
	if (!Array.isArray(content)) return "";
	return content
		.filter((part): part is { type: "text"; text: string } => {
			return typeof part === "object" && part !== null && (part as { type?: unknown }).type === "text";
		})
		.map((part) => part.text)
		.join("\n");
}

function lastAssistantText(event: { context: { llmMessages: Array<{ role: string; content?: unknown }> } }): string {
	const message = [...event.context.llmMessages].reverse().find((entry) => entry.role === "assistant");
	return message ? textOfMessage(message) : "";
}

function mentionsVerification(text: string): boolean {
	return /pre-existing|preexisting|unverified|verification|verifier|tests? fail/iu.test(text);
}

function truncate(value: string, limit = 20_000): string {
	if (value.length <= limit) return value;
	return `${value.slice(0, limit)}\n... output truncated ...`;
}

async function showText(ctx: ExtensionContext, title: string, text: string): Promise<void> {
	const safe = redactSecrets(truncate(text));
	if (ctx.hasUI) {
		await ctx.ui.editor(title, safe);
		return;
	}
	ctx.ui.notify(`${title}\n${safe.slice(0, 2_000)}`, "info");
}

function hunkLabel(hunk: string, index: number): string {
	const header = hunk.split("\n")[0] ?? "";
	const range = /^@@[^@]*@@/u.exec(header)?.[0] ?? "hunk";
	return `Undo hunk ${index + 1}: ${range}`;
}

function describeRecord(record: CheckpointRecord, index: number): string {
	return `${index}: ${record.label} (${new Date(record.createdAt).toLocaleString()})`;
}

async function confirmRestore(
	ctx: ExtensionContext,
	manager: CheckpointManager,
	record: CheckpointRecord,
): Promise<boolean> {
	if (!ctx.hasUI) {
		ctx.ui.notify("Restoring a checkpoint requires an interactive confirmation.", "error");
		return false;
	}
	let diff = "";
	try {
		diff = await manager.worktreeDiff(record.commit);
	} catch {
		diff = "";
	}
	const message = [
		`Restore checkpoint "${record.label}"?`,
		"Workspace changes since that checkpoint will be overwritten.",
		diff ? `\n${truncate(redactSecrets(diff), 6_000)}` : "\n(no visible diff)",
	].join("\n");
	return ctx.ui.confirm("Restore checkpoint", message, { blockedKind: "permission" });
}

async function confirmUndo(ctx: ExtensionContext, preview: string, path: string): Promise<boolean> {
	if (!ctx.hasUI) {
		ctx.ui.notify("Applying an undo requires an interactive confirmation.", "error");
		return false;
	}
	return ctx.ui.confirm(
		"Apply selected undo",
		`Restore the selected ${path} change? A backup checkpoint is created first.\n\n${truncate(redactSecrets(preview), 6_000)}`,
		{ blockedKind: "permission" },
	);
}

async function userGit(cwd: string, args: string[]): Promise<{ code: number; stdout: string; stderr: string }> {
	try {
		const result = await runFile("git", ["-C", cwd, ...args], {
			cwd,
			encoding: "utf-8",
			maxBuffer: 16 * 1024 * 1024,
			timeout: 30_000,
			windowsHide: true,
		});
		return { code: 0, stdout: result.stdout, stderr: result.stderr };
	} catch (error) {
		const record = error as { code?: unknown; stdout?: unknown; stderr?: unknown };
		return {
			code: typeof record.code === "number" ? record.code : 1,
			stdout: typeof record.stdout === "string" ? record.stdout : "",
			stderr: typeof record.stderr === "string" ? record.stderr : "",
		};
	}
}

export const siwahRecoveryExtension: ExtensionFactory = (pi: ExtensionAPI) => {
	const states = new Map<string, SessionState>();

	const getState = (ctx: ExtensionContext): SessionState => {
		const sessionId = ctx.sessionManager.getSessionId();
		const cwd = ctx.cwd;
		const existing = states.get(sessionId);
		if (existing && existing.cwd === cwd) return existing;
		const checkpoints =
			pi.getFlag("no-checkpoints") === true
				? null
				: new CheckpointManager({ workspace: cwd, sessionId, agentDir: getAgentDir() });
		const state: SessionState = {
			sessionId,
			cwd,
			checkpoints,
			verifier: undefined,
			runInitialized: false,
			runDirty: false,
			baseline: null,
			repairAttempts: 0,
			preExistingNudged: false,
		};
		states.set(sessionId, state);
		return state;
	};

	const getVerifier = (state: SessionState, force = false): Verifier | null => {
		if (state.verifier) return state.verifier;
		if (!force && pi.getFlag("no-verify") === true) return null;
		state.verifier = new Verifier({
			workspace: state.cwd,
			sessionId: state.sessionId,
			authorize: async (command) => {
				const result = await authorizeSiwahToolCall({
					sessionId: state.sessionId,
					cwd: state.cwd,
					toolName: "bash",
					toolCallId: `verify:${command.name}`,
					input: { command: command.command },
				});
				return { allow: result.allow, ...(result.reason ? { reason: result.reason } : {}) };
			},
		});
		return state.verifier;
	};

	const ensureInitial = async (state: SessionState): Promise<void> => {
		if (state.runInitialized) return;
		state.runInitialized = true;
		await state.checkpoints?.initial();
	};

	const showVerifyReport = async (ctx: ExtensionContext, report: VerifyReport): Promise<void> => {
		await showText(ctx, "Verification report", report.summary);
	};

	const restoreRecord = async (
		ctx: ExtensionContext,
		state: SessionState,
		record: CheckpointRecord,
	): Promise<void> => {
		if (!state.checkpoints) return;
		if (!(await confirmRestore(ctx, state.checkpoints, record))) return;
		try {
			await state.checkpoints.restore(record);
			ctx.ui.notify(`Restored checkpoint "${record.label}".`, "info");
		} catch (error) {
			ctx.ui.notify(error instanceof Error ? error.message : String(error), "error");
		}
	};

	const selectedUndo = async (
		ctx: ExtensionContext,
		state: SessionState,
		path: string,
		hunk: number | undefined,
	): Promise<void> => {
		if (!state.checkpoints) {
			ctx.ui.notify("Checkpoints are disabled.", "warning");
			return;
		}
		const turn = state.checkpoints.turnRange();
		if (!turn) {
			ctx.ui.notify("No recorded turn change is available.", "warning");
			return;
		}
		try {
			const undo = await SelectedUndo.load(state.checkpoints, path, turn.start.commit, turn.end.commit);
			const preview = undo.preview(hunk);
			if (!(await confirmUndo(ctx, preview.diff, path))) return;
			const result = await undo.apply(hunk);
			ctx.ui.notify(
				`Undid ${path}${hunk === undefined ? "" : ` hunk ${hunk + 1}`}${
					result.backup ? `; backup ${result.backup.label}` : ""
				}.`,
				"info",
			);
		} catch (error) {
			const message =
				error instanceof UndoConflict || error instanceof UndoUnavailable
					? error.message
					: error instanceof Error
						? error.message
						: String(error);
			ctx.ui.notify(message, "error");
		}
	};

	const changeFile = async (ctx: ExtensionContext, state: SessionState, baseId?: string): Promise<void> => {
		if (!state.checkpoints) {
			ctx.ui.notify("Checkpoints are disabled.", "warning");
			return;
		}
		const turn = state.checkpoints.turnRange(baseId);
		if (!turn) {
			ctx.ui.notify("No recorded turn change is available.", "warning");
			return;
		}
		const changes = await state.checkpoints.nameStatus(turn.start.commit, turn.end.commit);
		if (changes.length === 0) {
			ctx.ui.notify("No file changes in the latest turn.", "info");
			return;
		}
		if (!ctx.hasUI) {
			ctx.ui.notify(`Changed files:\n${changes.map((entry) => `${entry.status} ${entry.path}`).join("\n")}`, "info");
			return;
		}
		const labels = changes.map((entry) => `${entry.status} ${entry.path}`);
		const selected = await ctx.ui.select("Changes in the latest turn", labels, { blockedKind: "question" });
		if (!selected) return;
		const change = changes[labels.indexOf(selected)];
		if (!change) return;
		if (change.status.startsWith("R") || change.status.startsWith("C")) {
			ctx.ui.notify("Rename and copy changes require a checkpoint rewind.", "warning");
			return;
		}
		const path = change.path;
		let undo: SelectedUndo;
		let preview: { diff: string; hunks: string[] };
		try {
			undo = await SelectedUndo.load(state.checkpoints, path, turn.start.commit, turn.end.commit);
			preview = undo.preview();
		} catch (error) {
			ctx.ui.notify(error instanceof Error ? error.message : String(error), "error");
			return;
		}
		await showText(ctx, `Changes: ${path}`, preview.diff);
		const actions = ["Undo whole file", ...preview.hunks.map((hunk, index) => hunkLabel(hunk, index)), "Close"];
		const action = await ctx.ui.select("Undo action", actions, { blockedKind: "permission" });
		if (!action || action === "Close") return;
		const hunk =
			action === "Undo whole file" ? undefined : Number.parseInt(action.match(/hunk (\d+)/u)?.[1] ?? "", 10) - 1;
		try {
			const selectedPreview = undo.preview(hunk);
			if (!(await confirmUndo(ctx, selectedPreview.diff, path))) return;
			const result = await undo.apply(hunk);
			ctx.ui.notify(
				`Undid ${path}${hunk === undefined ? "" : ` hunk ${hunk + 1}`}${
					result.backup ? `; backup ${result.backup.label}` : ""
				}.`,
				"info",
			);
		} catch (error) {
			ctx.ui.notify(error instanceof Error ? error.message : String(error), "error");
		}
	};

	const workspaceChanges = async (ctx: ExtensionContext, cwd: string): Promise<void> => {
		const stat = await userGit(cwd, ["diff", "--no-ext-diff", "--no-color", "--stat"]);
		const diff = await userGit(cwd, ["diff", "--no-ext-diff", "--no-color", "--unified=3"]);
		if (stat.code !== 0 || diff.code !== 0) {
			ctx.ui.notify("Not a Git worktree, or Git is unavailable.", "warning");
			return;
		}
		await showText(ctx, "Workspace changes", `${stat.stdout}\n${diff.stdout}`.trim() || "No tracked changes.");
	};

	pi.registerFlag("no-checkpoints", {
		description: "Disable siwah shadow-git checkpoints for this run",
		type: "boolean",
		default: false,
	});
	pi.registerFlag("no-verify", {
		description: "Disable the automatic project verifier for this run",
		type: "boolean",
		default: false,
	});

	pi.registerCommand("checkpoints", {
		description: "List the session's shadow-git checkpoints",
		handler: async (_args, ctx) => {
			const state = getState(ctx);
			const records = state.checkpoints?.list() ?? [];
			if (records.length === 0) {
				ctx.ui.notify("No checkpoints yet.", "info");
				return;
			}
			await showText(ctx, "Checkpoints", records.map((record, index) => describeRecord(record, index)).join("\n"));
		},
	});

	pi.registerCommand("undo", {
		description: "Restore the previous checkpoint or undo a file change",
		handler: async (args, ctx) => {
			const state = getState(ctx);
			const value = args.trim();
			if (value) {
				const match = /^(.*?)\s+hunk\s+(\d+)$/u.exec(value);
				const path = (match?.[1] ?? value).trim();
				const hunk = match ? Number.parseInt(match[2], 10) - 1 : undefined;
				await selectedUndo(ctx, state, path, hunk);
				return;
			}
			const records = state.checkpoints?.list() ?? [];
			if (records.length < 2) {
				ctx.ui.notify("No earlier checkpoint is available.", "warning");
				return;
			}
			await restoreRecord(ctx, state, records[records.length - 2]);
		},
	});

	pi.registerCommand("rewind", {
		description: "Restore a checkpoint (optional step count)",
		handler: async (args, ctx) => {
			const state = getState(ctx);
			const records = state.checkpoints?.list() ?? [];
			if (records.length === 0) {
				ctx.ui.notify("No checkpoints yet.", "info");
				return;
			}
			const value = args.trim();
			if (value) {
				const steps = Number.parseInt(value, 10);
				if (!Number.isFinite(steps) || steps < 1 || steps >= records.length) {
					ctx.ui.notify("Usage: /rewind [steps]", "warning");
					return;
				}
				await restoreRecord(ctx, state, records[records.length - 1 - steps]);
				return;
			}
			if (!ctx.hasUI) {
				ctx.ui.notify("Usage: /rewind <steps>", "warning");
				return;
			}
			const selected = await ctx.ui.select(
				"Restore checkpoint",
				records.map((record, index) => describeRecord(record, index)),
				{ blockedKind: "permission" },
			);
			if (!selected) return;
			const index = Number.parseInt(selected.split(":")[0] ?? "", 10);
			const record = records[index];
			if (record) await restoreRecord(ctx, state, record);
		},
	});

	pi.registerCommand("changes", {
		description: "Review file diffs for the latest turn or workspace",
		handler: async (args, ctx) => {
			const state = getState(ctx);
			const value = args.trim();
			if (value.toLowerCase() === "workspace") {
				await workspaceChanges(ctx, ctx.cwd);
				return;
			}
			await changeFile(ctx, state, value || undefined);
		},
	});

	pi.registerCommand("verify", {
		description: "Run the project verifier and show the report",
		handler: async (_args, ctx) => {
			const state = getState(ctx);
			const verifier = getVerifier(state, true);
			if (!verifier) {
				ctx.ui.notify("The verifier is disabled.", "warning");
				return;
			}
			const report = await verifier.run(ctx.signal);
			ctx.ui.setStatus(VERIFY_STATUS_KEY, `verify: ${report.status}`);
			await showVerifyReport(ctx, report);
		},
	});

	pi.on("session_start", async (_event, ctx) => {
		getState(ctx);
		ctx.ui.setStatus(VERIFY_STATUS_KEY, undefined);
	});

	pi.on("session_shutdown", async (_event, ctx) => {
		states.delete(ctx.sessionManager.getSessionId());
		ctx.ui.setStatus(VERIFY_STATUS_KEY, undefined);
	});

	pi.on("before_agent_start", async (event, ctx) => {
		if (event.messageType !== "user") return;
		const state = getState(ctx);
		state.runInitialized = false;
		state.runDirty = false;
		state.baseline = null;
		state.verifier = undefined;
		state.repairAttempts = 0;
		state.preExistingNudged = false;
	});

	pi.on("tool_call", async (event, ctx) => {
		const state = getState(ctx);
		if (!state.checkpoints || !WORKSPACE_CHANGING_TOOLS.has(event.toolName)) return;
		await ensureInitial(state);
		if (
			(event.toolName === "bash" || event.toolName === "powershell") &&
			typeof event.input.command === "string" &&
			isRiskyCommand(event.input.command)
		) {
			await state.checkpoints.snapshot("before risky bash", { allowEmpty: true });
		}
		if (state.baseline === null && FILE_CHANGING_TOOLS.has(event.toolName)) {
			const verifier = getVerifier(state);
			if (verifier?.available) {
				ctx.ui.setStatus(VERIFY_STATUS_KEY, "verify: baseline");
				state.baseline = await verifier.run(ctx.signal);
			}
		}
	});

	pi.on("tool_result", async (event, ctx) => {
		const state = getState(ctx);
		if (!WORKSPACE_CHANGING_TOOLS.has(event.toolName)) return;
		if (FILE_CHANGING_TOOLS.has(event.toolName) || event.toolName === "task") {
			state.runDirty = true;
		}
		if (!state.checkpoints) return;
		if (FILE_CHANGING_TOOLS.has(event.toolName) && event.isError) return;
		await state.checkpoints.snapshot(`${event.toolName}:${event.toolCallId}`);
	});

	pi.on("agent_before_settle", async (event, ctx) => {
		const state = getState(ctx);
		if (!state.runDirty || event.outcome !== "completed") return;
		const verifier = getVerifier(state);
		if (!verifier) return;
		let report: VerifyReport;
		try {
			report = await verifier.run(ctx.signal);
		} catch (error) {
			ctx.ui.notify(`Verifier failed to run: ${error instanceof Error ? error.message : String(error)}`, "error");
			return;
		}
		if (ctx.signal?.aborted) return;
		const failures = newFailures(report, state.baseline);
		ctx.ui.setStatus(VERIFY_STATUS_KEY, `verify: ${report.status}`);
		if (failures.length > 0) {
			const summary = report.summary;
			if (state.repairAttempts < verifier.maxRepairSteps) {
				state.repairAttempts++;
				return {
					entries: [
						...event.entries,
						{
							type: "custom_message",
							customType: "siwah-verifier",
							content: [
								"The verifier found a regression or an unfinished check.",
								"Fix the failures and rerun the affected verification.",
								"Do not claim that verification passed.",
								"",
								summary,
							].join("\n"),
							display: false,
						},
					],
					continue: true,
				};
			}
			ctx.ui.notify("Verification is still failing; not claiming success.", "error");
			return {
				entries: [
					...event.entries,
					{
						type: "custom_message",
						customType: "siwah-verifier-failed",
						content: [
							`Verification still fails after ${state.repairAttempts} repair attempt(s).`,
							"Treat the task as unverified.",
							"",
							summary,
						].join("\n"),
						display: true,
					},
				],
				continue: false,
			};
		}
		if (
			hasPreExistingFailures(report, state.baseline) &&
			!state.preExistingNudged &&
			!mentionsVerification(lastAssistantText(event))
		) {
			state.preExistingNudged = true;
			return {
				entries: [
					...event.entries,
					{
						type: "custom_message",
						customType: "siwah-verifier-preexisting",
						content: [
							"The verifier still reports checks that failed before your edits.",
							"Do not claim that verification passed. Name the failing checks and state that they are pre-existing or unverified.",
							"",
							report.summary,
						].join("\n"),
						display: false,
					},
				],
				continue: true,
			};
		}
	});
};

export default siwahRecoveryExtension;
