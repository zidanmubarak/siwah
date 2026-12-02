import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fauxAssistantMessage, fauxToolCall } from "@zidanmubarak/siwah-ai";
import type { ExtensionAPI, ExtensionContext } from "@zidanmubarak/siwah-coding-agent";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { CheckpointManager } from "../src/siwah/recovery/checkpoints.ts";
import { siwahRecoveryExtension } from "../src/siwah/recovery/extension.ts";
import { createHarness } from "./suite/harness.ts";

type Handler = (event: unknown, ctx: ExtensionContext) => Promise<unknown> | unknown;
type CommandHandler = (args: string, ctx: ExtensionContext) => Promise<void>;

const tempDirs: string[] = [];

function tempDir(prefix: string): string {
	const dir = mkdtempSync(join(tmpdir(), prefix));
	tempDirs.push(dir);
	return dir;
}

function setAgentDir(path: string): string | undefined {
	const previous = process.env.SIWAH_CODING_AGENT_DIR;
	process.env.SIWAH_CODING_AGENT_DIR = path;
	return previous;
}

function restoreAgentDir(previous: string | undefined): void {
	if (previous === undefined) delete process.env.SIWAH_CODING_AGENT_DIR;
	else process.env.SIWAH_CODING_AGENT_DIR = previous;
}

interface Harness {
	pi: ExtensionAPI;
	handlers: Map<string, Handler[]>;
	commands: Map<string, CommandHandler>;
	flags: Map<string, boolean | string | undefined>;
	emit(name: string, event: unknown, ctx: ExtensionContext): Promise<unknown>;
}

function extensionHarness(): Harness {
	const handlers = new Map<string, Handler[]>();
	const commands = new Map<string, CommandHandler>();
	const flags = new Map<string, boolean | string | undefined>();
	const pi = {
		registerFlag: (name: string, options: { type?: "boolean" | "string"; default?: boolean | string }) => {
			flags.set(name, options.default ?? (options.type === "string" ? undefined : false));
		},
		getFlag: (name: string) => flags.get(name) ?? false,
		registerCommand: (name: string, options: { handler: CommandHandler }) => commands.set(name, options.handler),
		on: (name: string, handler: Handler) => handlers.set(name, [...(handlers.get(name) ?? []), handler]),
	} as unknown as ExtensionAPI;
	siwahRecoveryExtension(pi);
	return {
		pi,
		handlers,
		commands,
		flags,
		async emit(name, event, ctx) {
			let result: unknown;
			for (const handler of handlers.get(name) ?? []) result = await handler(event, ctx);
			return result;
		},
	};
}

function context(workspace: string, sessionId: string, confirm = true): ExtensionContext {
	const notifications: string[] = [];
	return {
		cwd: workspace,
		mode: "tui",
		hasUI: true,
		sessionManager: {
			getSessionId: () => sessionId,
			getCwd: () => workspace,
			getBranch: () => [],
			getEntries: () => [],
		},
		ui: {
			notify: (message: string) => notifications.push(message),
			setStatus: () => {},
			confirm: async () => confirm,
			select: async (_title: string, options: string[]) => options[0],
			editor: async () => undefined,
			selectNotifications: notifications,
		},
	} as unknown as ExtensionContext;
}

function managerFor(workspace: string, agentDir: string, sessionId: string): CheckpointManager {
	return new CheckpointManager({ workspace, sessionId, agentDir });
}

let previousAgentDir: string | undefined;

beforeEach(() => {
	previousAgentDir = process.env.SIWAH_CODING_AGENT_DIR;
});

afterEach(() => {
	restoreAgentDir(previousAgentDir);
	for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe("siwah recovery extension", () => {
	it("records a checkpoint after a write and restores it through /undo", async () => {
		const workspace = tempDir("siwah-recovery-ext-ws-");
		const agentDir = tempDir("siwah-recovery-ext-agent-");
		setAgentDir(agentDir);
		const sessionId = "ses_recovery_undo";
		const harness = extensionHarness();
		const ctx = context(workspace, sessionId);

		await harness.emit("before_agent_start", { messageType: "user", prompt: "edit" }, ctx);
		await harness.emit(
			"tool_call",
			{ toolName: "write", toolCallId: "call-1", input: { path: "note.txt", content: "one" } },
			ctx,
		);
		writeFileSync(join(workspace, "note.txt"), "one\n");
		await harness.emit(
			"tool_result",
			{ toolName: "write", toolCallId: "call-1", input: { path: "note.txt" }, isError: false, content: [] },
			ctx,
		);

		const manager = managerFor(workspace, agentDir, sessionId);
		expect(manager.list().map((record) => record.label)).toEqual(["initial", "write:call-1"]);
		expect(harness.commands.has("undo")).toBe(true);

		await harness.commands.get("undo")?.("", ctx);
		expect(() => readFileSync(join(workspace, "note.txt"))).toThrow();
		expect(manager.list().map((record) => record.label)).toEqual(["initial", "write:call-1"]);
	});

	it("asks the verifier to repair a regression before settling", async () => {
		const workspace = tempDir("siwah-recovery-verify-ws-");
		const agentDir = tempDir("siwah-recovery-verify-agent-");
		setAgentDir(agentDir);
		writeFileSync(
			join(workspace, "check.js"),
			[
				"const fs = require('node:fs');",
				"const text = fs.existsSync('note.txt') ? fs.readFileSync('note.txt', 'utf-8') : 'good';",
				"process.exit(text.includes('bad') ? 1 : 0);",
			].join("\n"),
		);
		writeFileSync(join(workspace, "verify.toml"), '[commands]\ntest = "node check.js"\n');
		const sessionId = "ses_recovery_verify";
		const harness = extensionHarness();
		const ctx = context(workspace, sessionId);

		await harness.emit("before_agent_start", { messageType: "user", prompt: "edit" }, ctx);
		await harness.emit(
			"tool_call",
			{ toolName: "write", toolCallId: "call-1", input: { path: "note.txt", content: "bad" } },
			ctx,
		);
		writeFileSync(join(workspace, "note.txt"), "bad\n");
		await harness.emit(
			"tool_result",
			{ toolName: "write", toolCallId: "call-1", input: { path: "note.txt" }, isError: false, content: [] },
			ctx,
		);

		const repair = await harness.emit(
			"agent_before_settle",
			{ outcome: "completed", entries: [], context: { llmMessages: [] } },
			ctx,
		);
		expect(repair).toMatchObject({ continue: true, entries: [{ type: "custom_message" }] });

		writeFileSync(join(workspace, "note.txt"), "good\n");
		const settled = await harness.emit(
			"agent_before_settle",
			{ outcome: "completed", entries: [], context: { llmMessages: [] } },
			ctx,
		);
		expect(settled).toBeUndefined();
	});

	it("stops the repair loop after three attempts and leaves a visible failure note", async () => {
		const workspace = tempDir("siwah-recovery-cap-ws-");
		const agentDir = tempDir("siwah-recovery-cap-agent-");
		setAgentDir(agentDir);
		writeFileSync(
			join(workspace, "check.js"),
			[
				"const fs = require('node:fs');",
				"const text = fs.existsSync('note.txt') ? fs.readFileSync('note.txt', 'utf-8') : 'good';",
				"process.exit(text.includes('bad') ? 1 : 0);",
			].join("\n"),
		);
		writeFileSync(join(workspace, "verify.toml"), '[commands]\ntest = "node check.js"\n');
		const sessionId = "ses_recovery_cap";
		const harness = extensionHarness();
		const ctx = context(workspace, sessionId);

		await harness.emit("before_agent_start", { messageType: "user", prompt: "edit" }, ctx);
		await harness.emit(
			"tool_call",
			{ toolName: "write", toolCallId: "call-1", input: { path: "note.txt", content: "bad" } },
			ctx,
		);
		writeFileSync(join(workspace, "note.txt"), "bad\n");
		await harness.emit(
			"tool_result",
			{ toolName: "write", toolCallId: "call-1", input: { path: "note.txt" }, isError: false, content: [] },
			ctx,
		);

		let result: unknown;
		for (let attempt = 0; attempt < 4; attempt++) {
			result = await harness.emit(
				"agent_before_settle",
				{ outcome: "completed", entries: [], context: { llmMessages: [] } },
				ctx,
			);
		}
		expect(result).toMatchObject({
			continue: false,
			entries: [{ type: "custom_message", customType: "siwah-verifier-failed", display: true }],
		});
	});
});

describe("recovery extension in the agent pipeline", () => {
	it("creates a checkpoint when the built-in write tool changes a file", async () => {
		const agentDir = tempDir("siwah-recovery-pipeline-agent-");
		const previous = setAgentDir(agentDir);
		try {
			const harness = await createHarness({ extensionFactories: [siwahRecoveryExtension] });
			try {
				harness.setResponses([
					fauxAssistantMessage([fauxToolCall("write", { path: "note.txt", content: "hello\n" })], {
						stopReason: "toolUse",
					}),
					fauxAssistantMessage("done"),
				]);
				await harness.session.prompt("write a note");
				const manager = managerFor(harness.tempDir, agentDir, harness.session.sessionId);
				const labels = manager.list().map((record) => record.label);
				expect(labels).toContain("initial");
				expect(labels.some((label) => label.startsWith("write:"))).toBe(true);
			} finally {
				harness.cleanup();
			}
		} finally {
			restoreAgentDir(previous);
		}
	});
});
