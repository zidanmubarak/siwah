import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fauxAssistantMessage, fauxToolCall } from "@zidanmubarak/siwah-ai";
import type { ExtensionAPI, ExtensionContext } from "@zidanmubarak/siwah-coding-agent";
import { afterEach, describe, expect, it } from "vitest";
import {
	authorizeSiwahToolCall,
	setSiwahReadOnly,
	unregisterSiwahPermissionController,
} from "../src/siwah/permissions/controller.ts";
import { siwahWorkflowExtension } from "../src/siwah/workflow/extension.ts";
import { applyHarnessImport, buildHarnessImport, formatImportPlan } from "../src/siwah/workflow/import-harness.ts";
import { planPath } from "../src/siwah/workflow/plan.ts";
import { createHarness, getMessageText, getToolResult } from "./suite/harness.ts";

type Handler = (event: unknown, ctx: ExtensionContext) => Promise<unknown> | unknown;
type CommandHandler = (args: string, ctx: ExtensionContext) => Promise<void>;
type ToolDefinition = {
	name: string;
	execute: (
		toolCallId: string,
		params: Record<string, unknown>,
		signal: undefined,
		onUpdate: undefined,
		ctx: ExtensionContext,
	) => Promise<{ content: Array<{ type: string; text?: string }>; details?: unknown; isError?: boolean }>;
};

interface WorkflowHarness {
	pi: ExtensionAPI;
	handlers: Map<string, Handler[]>;
	commands: Map<string, CommandHandler>;
	tools: Map<string, ToolDefinition>;
	activeTools: string[];
	entries: Array<{ type: string; customType?: string; data?: unknown }>;
	sentMessages: string[];
	notifications: string[];
	statuses: Map<string, string | undefined>;
	widgets: Map<string, string[] | undefined>;
	selections: Array<string | undefined>;
	inputs: Array<string | undefined>;
	ctx: ExtensionContext;
	emit(name: string, event: unknown): Promise<unknown>;
}

const tempDirs: string[] = [];

function tempDir(prefix: string): string {
	const dir = mkdtempSync(join(tmpdir(), prefix));
	tempDirs.push(dir);
	return dir;
}

function context(workspace: string, sessionId: string): ExtensionContext {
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
	} as unknown as ExtensionContext;
}

function workflowHarness(workspace: string, sessionId: string, activeTools: string[]): WorkflowHarness {
	const handlers = new Map<string, Handler[]>();
	const commands = new Map<string, CommandHandler>();
	const tools = new Map<string, ToolDefinition>();
	const entries: Array<{ type: string; customType?: string; data?: unknown }> = [];
	const sentMessages: string[] = [];
	const notifications: string[] = [];
	const statuses = new Map<string, string | undefined>();
	const widgets = new Map<string, string[] | undefined>();
	const selections: Array<string | undefined> = [];
	const inputs: Array<string | undefined> = [];
	const ctx = context(workspace, sessionId);
	Object.assign(ctx, {
		ui: {
			select: async (_title: string, options: string[]) => selections.shift() ?? options[0],
			input: async () => inputs.shift(),
			editor: async () => undefined,
			notify: (message: string) => notifications.push(message),
			setStatus: (key: string, value: string | undefined) => statuses.set(key, value),
			setWidget: (key: string, value: string[] | undefined) => widgets.set(key, value),
			confirm: async () => true,
		},
	});
	Object.assign(ctx.sessionManager as object, { getBranch: () => entries });
	const pi = {
		registerFlag: () => {},
		getFlag: () => false,
		registerCommand: (name: string, options: { handler: CommandHandler }) => commands.set(name, options.handler),
		registerTool: (definition: ToolDefinition) => tools.set(definition.name, definition),
		on: (name: string, handler: Handler) => handlers.set(name, [...(handlers.get(name) ?? []), handler]),
		getActiveTools: () => [...activeTools],
		setActiveTools: (names: string[]) => {
			activeTools.splice(0, activeTools.length, ...names);
		},
		appendEntry: (customType: string, data?: unknown) => entries.push({ type: "custom", customType, data }),
		sendUserMessage: async (message: string) => sentMessages.push(message),
	} as unknown as ExtensionAPI;
	siwahWorkflowExtension(pi);
	return {
		pi,
		handlers,
		commands,
		tools,
		activeTools,
		entries,
		sentMessages,
		notifications,
		statuses,
		widgets,
		selections,
		inputs,
		ctx,
		async emit(name, event) {
			let result: unknown;
			for (const handler of handlers.get(name) ?? []) result = await handler(event, ctx);
			return result;
		},
	};
}

afterEach(() => {
	for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe("workflow plan mode", () => {
	it("hides write tools, denies a replayed write in core, and restores them on /build", async () => {
		const workspace = tempDir("siwah-workflow-plan-");
		const agentDir = tempDir("siwah-workflow-agent-");
		const previousAgentDir = process.env.SIWAH_CODING_AGENT_DIR;
		process.env.SIWAH_CODING_AGENT_DIR = agentDir;
		const harness = workflowHarness(workspace, "ses_plan", ["read", "write", "edit", "bash", "todo", "ask_user"]);
		try {
			await harness.emit("session_start", {});
			await harness.commands.get("plan")?.("", harness.ctx);
			expect(harness.activeTools).not.toContain("write");
			expect(harness.statuses.get("siwah-plan")).toBe("plan");
			await expect(
				authorizeSiwahToolCall({
					sessionId: "ses_plan",
					cwd: workspace,
					toolName: "write",
					toolCallId: "call-1",
					input: { path: "x.txt", content: "x" },
				}),
			).resolves.toMatchObject({ allow: false, reason: expect.stringContaining("Plan mode is read-only") });
			await harness.commands.get("build")?.("", harness.ctx);
			expect(harness.activeTools).toContain("write");
			expect(harness.statuses.get("siwah-plan")).toBeUndefined();
			await expect(
				authorizeSiwahToolCall({
					sessionId: "ses_plan",
					cwd: workspace,
					toolName: "write",
					toolCallId: "call-2",
					input: { path: "x.txt", content: "x" },
				}),
			).resolves.toMatchObject({ allow: true });
		} finally {
			unregisterSiwahPermissionController("ses_plan");
			if (previousAgentDir === undefined) delete process.env.SIWAH_CODING_AGENT_DIR;
			else process.env.SIWAH_CODING_AGENT_DIR = previousAgentDir;
		}
	});

	it("writes the final plan text to the configured plan file", async () => {
		const workspace = tempDir("siwah-workflow-file-");
		const harness = workflowHarness(workspace, "ses_plan_file", ["read", "write"]);
		await harness.emit("session_start", {});
		await harness.commands.get("plan")?.("", harness.ctx);
		await harness.emit("turn_end", {
			outcome: "completed",
			message: { role: "assistant", content: [{ type: "text", text: "1. Inspect\n2. Change" }] },
			toolResults: [],
		});
		const text = readFileSync(planPath(workspace), "utf-8");
		expect(text).toContain("1. Inspect");
		expect(text).toContain("2. Change");
		expect(text).toContain("Generated by siwah");
	});

	it("injects plan context and removes it after build", async () => {
		const workspace = tempDir("siwah-workflow-context-");
		const harness = workflowHarness(workspace, "ses_plan_context", ["read"]);
		await harness.emit("session_start", {});
		await harness.commands.get("plan")?.("", harness.ctx);
		const injected = await harness.emit("before_agent_start", { messageType: "user", prompt: "plan" });
		expect(injected).toMatchObject({ message: { customType: "siwah-plan-context" } });
		await harness.commands.get("build")?.("", harness.ctx);
		const filtered = await harness.emit("context", {
			messages: [
				{ role: "custom", customType: "siwah-plan-context", content: "stale" },
				{ role: "user", content: "hello" },
			],
		});
		expect(filtered).toMatchObject({ messages: [{ role: "user", content: "hello" }] });
	});
});

describe("workflow core enforcement", () => {
	it("blocks a write through the real agent pipeline while read-only", async () => {
		const harness = await createHarness();
		try {
			setSiwahReadOnly(harness.session.sessionId, {
				allowedTools: new Set(["ask_user", "todo", "tool_search"]),
			});
			harness.setResponses([
				fauxAssistantMessage([fauxToolCall("write", { path: "x.txt", content: "x" })], {
					stopReason: "toolUse",
				}),
				fauxAssistantMessage("done"),
			]);
			await harness.session.prompt("write a file");
			expect(getMessageText(getToolResult(harness, "write"))).toContain("Plan mode is read-only");
			expect(() => readFileSync(join(harness.tempDir, "x.txt"))).toThrow();
		} finally {
			setSiwahReadOnly(harness.session.sessionId);
			harness.cleanup();
		}
	});
});

describe("workflow todo tool", () => {
	it("updates, persists, and renders the todo list", async () => {
		const workspace = tempDir("siwah-workflow-todo-");
		const harness = workflowHarness(workspace, "ses_todo", ["read", "todo"]);
		const todo = harness.tools.get("todo");
		expect(todo).toBeDefined();
		if (!todo) return;
		const result = await todo.execute(
			"call-1",
			{ items: [{ content: "Inspect", status: "in_progress" }, { content: "Edit" }] },
			undefined,
			undefined,
			harness.ctx,
		);
		expect(result.content[0]?.text).toContain("[in_progress] 1: Inspect");
		expect(result.content[0]?.text).toContain("[pending] 2: Edit");
		expect(harness.entries.at(-1)).toMatchObject({ customType: "siwah-workflow" });
		expect(harness.statuses.get("siwah-todos")).toContain("0/2");
		expect(harness.widgets.get("siwah-todos")).toEqual(["[>] 1. Inspect", "[ ] 2. Edit"]);
	});
});

describe("workflow ask_user tool", () => {
	it("returns a single choice", async () => {
		const workspace = tempDir("siwah-workflow-ask-");
		const harness = workflowHarness(workspace, "ses_ask", ["read", "ask_user"]);
		harness.selections.push("Yes");
		const ask = harness.tools.get("ask_user");
		if (!ask) throw new Error("missing ask_user");
		const result = await ask.execute(
			"call-1",
			{ question: "Continue?", options: [{ label: "Yes" }, { label: "No" }] },
			undefined,
			undefined,
			harness.ctx,
		);
		expect(result.content[0]?.text).toBe("Yes");
	});

	it("supports multi-select and custom answers", async () => {
		const workspace = tempDir("siwah-workflow-multi-");
		const harness = workflowHarness(workspace, "ses_multi", ["read", "ask_user"]);
		harness.selections.push("[ ] A", "Done");
		const ask = harness.tools.get("ask_user");
		if (!ask) throw new Error("missing ask_user");
		const multi = await ask.execute(
			"call-1",
			{ question: "Pick", multiple: true, allow_custom: false, options: [{ label: "A" }, { label: "B" }] },
			undefined,
			undefined,
			harness.ctx,
		);
		expect(multi.content[0]?.text).toBe("A");

		harness.selections.push("Type a different answer...");
		harness.inputs.push("Custom");
		const custom = await ask.execute(
			"call-2",
			{ question: "Value?", options: [{ label: "Default" }] },
			undefined,
			undefined,
			harness.ctx,
		);
		expect(custom.content[0]?.text).toBe("Custom");
	});

	it("fails closed without an interactive UI", async () => {
		const workspace = tempDir("siwah-workflow-no-ui-");
		const harness = workflowHarness(workspace, "ses_no_ui", ["read", "ask_user"]);
		(harness.ctx as unknown as { hasUI: boolean }).hasUI = false;
		const ask = harness.tools.get("ask_user");
		if (!ask) throw new Error("missing ask_user");
		const result = await ask.execute("call-1", { question: "Q?" }, undefined, undefined, harness.ctx);
		expect(result.isError).toBe(true);
	});
});

describe("1.x harness import", () => {
	it("previews, copies safe resources, and skips credentials or unsupported configuration", () => {
		const source = tempDir("siwah-import-source-");
		const destination = tempDir("siwah-import-dest-");
		mkdirSync(join(source, "skills", "helpful"), { recursive: true });
		writeFileSync(join(source, "skills", "helpful", "SKILL.md"), "---\nname: helpful\n---\nUse this.\n");
		writeFileSync(join(source, "skills", "helpful", "notes.txt"), "notes\n");
		mkdirSync(join(source, "skills", "secret"), { recursive: true });
		writeFileSync(join(source, "skills", "secret", "SKILL.md"), `token=ghp_${"a".repeat(36)}\n`);
		mkdirSync(join(source, "commands"), { recursive: true });
		writeFileSync(
			join(source, "commands", "review.md"),
			"---\nname: review\ndescription: Review\n---\nReview $ARGUMENTS\n",
		);
		mkdirSync(join(source, "tool_guidance"), { recursive: true });
		writeFileSync(join(source, "tool_guidance", "a.md"), "Guidance text.\n");
		writeFileSync(join(source, "config.toml"), "[providers]\n");
		writeFileSync(join(source, "mcp.json"), "{}\n");

		const plan = buildHarnessImport(source, destination);
		const text = formatImportPlan(plan);
		expect(text).toContain("copy");
		expect(text).toContain("config.toml");
		expect(text).toContain("skip");
		expect(() => readFileSync(join(destination, "skills", "helpful", "SKILL.md"))).toThrow();
		const result = applyHarnessImport(plan);
		expect(result.copied).toBe(4);
		expect(readFileSync(join(destination, "skills", "helpful", "SKILL.md"), "utf-8")).toContain("Use this.");
		expect(readFileSync(join(destination, "skills", "helpful", "notes.txt"), "utf-8")).toBe("notes\n");
		expect(readFileSync(join(destination, "prompts", "review.md"), "utf-8")).toContain("Review $ARGUMENTS");
		expect(readFileSync(join(destination, "APPEND_SYSTEM.md"), "utf-8")).toContain("Guidance text.");
		expect(() => readFileSync(join(destination, "config.toml"))).toThrow();
		expect(() => readFileSync(join(destination, "mcp.json"))).toThrow();
		expect(() => readFileSync(join(destination, "skills", "secret", "SKILL.md"))).toThrow();

		const again = applyHarnessImport(buildHarnessImport(source, destination));
		expect(again.copied).toBe(0);
	});
});
