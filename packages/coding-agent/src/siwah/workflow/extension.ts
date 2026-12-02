/** siwah workflow extension: plan mode, todos, user questions, and 1.x harness import. */

import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { Type } from "typebox";
import { CONFIG_DIR_NAME, getAgentDir } from "../../config.ts";
import type { ExtensionAPI, ExtensionContext, ExtensionFactory } from "../../core/extensions/types.ts";
import { setSiwahReadOnly } from "../permissions/controller.ts";
import { redactSecrets } from "../permissions/redact.ts";
import { applyHarnessImport, buildHarnessImport, formatImportPlan } from "./import-harness.ts";
import { assistantText, PLAN_MODE_PROMPT, planExists, writePlan } from "./plan.ts";
import { askQuestions, formatAnswers, normalizeQuestions } from "./questions.ts";
import { normalizeTodoItems, type TodoItem, todoSummary, todoText } from "./todos.ts";

const PLAN_STATUS_KEY = "siwah-plan";
const TODO_STATUS_KEY = "siwah-todos";
const TODO_WIDGET_KEY = "siwah-todos";
const WORKFLOW_ENTRY = "siwah-workflow";
const PLAN_CONTEXT = "siwah-plan-context";
const READ_ONLY_TOOLS = new Set(["ask_user", "todo", "tool_search"]);

interface WorkflowState {
	planMode: boolean;
	todos: TodoItem[];
	savedTools?: string[];
}

async function showText(ctx: ExtensionContext, title: string, text: string): Promise<void> {
	const safe = redactSecrets(text.length > 20_000 ? `${text.slice(0, 20_000)}\n... truncated ...` : text);
	if (ctx.hasUI) {
		await ctx.ui.editor(title, safe);
		return;
	}
	ctx.ui.notify(`${title}\n${safe.slice(0, 2_000)}`, "info");
}

function updateTodoUi(ctx: ExtensionContext, todos: readonly TodoItem[]): void {
	ctx.ui.setStatus(TODO_STATUS_KEY, todoSummary(todos));
	if (ctx.mode !== "tui") return;
	if (todos.length === 0) {
		ctx.ui.setWidget(TODO_WIDGET_KEY, undefined);
		return;
	}
	ctx.ui.setWidget(
		TODO_WIDGET_KEY,
		todos.map((item) => {
			const mark = item.status === "done" ? "[x]" : item.status === "in_progress" ? "[>]" : "[ ]";
			const suffix = item.status === "blocked" ? " (blocked)" : "";
			return `${mark} ${item.id}. ${item.content}${suffix}`;
		}),
	);
}

function updatePlanUi(ctx: ExtensionContext, enabled: boolean): void {
	ctx.ui.setStatus(PLAN_STATUS_KEY, enabled ? "plan" : undefined);
}

function restoreTodos(value: unknown): TodoItem[] {
	if (!Array.isArray(value)) return [];
	try {
		return normalizeTodoItems(value);
	} catch {
		return [];
	}
}

export const siwahWorkflowExtension: ExtensionFactory = (pi: ExtensionAPI) => {
	const states = new Map<string, WorkflowState>();

	const restoreFromBranch = (ctx: ExtensionContext, state: WorkflowState): void => {
		const last = ctx.sessionManager
			.getBranch()
			.filter((entry) => entry.type === "custom" && entry.customType === WORKFLOW_ENTRY)
			.at(-1);
		const data =
			last && last.type === "custom" && last.data && typeof last.data === "object"
				? (last.data as { planMode?: unknown; todos?: unknown })
				: undefined;
		state.planMode = data?.planMode === true;
		state.todos = restoreTodos(data?.todos);
		updateTodoUi(ctx, state.todos);
	};

	const persist = (state: WorkflowState): void => {
		pi.appendEntry(WORKFLOW_ENTRY, { planMode: state.planMode, todos: state.todos });
	};

	const getState = (ctx: ExtensionContext): WorkflowState => {
		const sessionId = ctx.sessionManager.getSessionId();
		let state = states.get(sessionId);
		if (!state) {
			state = { planMode: false, todos: [] };
			states.set(sessionId, state);
			restoreFromBranch(ctx, state);
			if (state.planMode) {
				state.savedTools = pi.getActiveTools();
				pi.setActiveTools(state.savedTools.filter((name) => name !== "edit" && name !== "write"));
				setSiwahReadOnly(sessionId, { allowedTools: READ_ONLY_TOOLS });
			}
			updatePlanUi(ctx, state.planMode);
			if (pi.getFlag("plan") === true && !state.planMode) enablePlan(ctx, state);
		}
		return state;
	};

	const enablePlan = (ctx: ExtensionContext, state: WorkflowState): void => {
		if (state.planMode) return;
		state.savedTools = pi.getActiveTools();
		state.planMode = true;
		pi.setActiveTools(state.savedTools.filter((name) => name !== "edit" && name !== "write"));
		setSiwahReadOnly(ctx.sessionManager.getSessionId(), { allowedTools: READ_ONLY_TOOLS });
		updatePlanUi(ctx, true);
		persist(state);
		ctx.ui.notify("Plan mode enabled: workspace changes are blocked.", "info");
	};

	const disablePlan = (ctx: ExtensionContext, state: WorkflowState): void => {
		if (!state.planMode) return;
		state.planMode = false;
		if (state.savedTools) pi.setActiveTools(state.savedTools);
		state.savedTools = undefined;
		setSiwahReadOnly(ctx.sessionManager.getSessionId());
		updatePlanUi(ctx, false);
		persist(state);
		ctx.ui.notify("Build mode enabled: full tool access restored.", "info");
	};

	pi.registerFlag("plan", {
		description: "Start in read-only plan mode",
		type: "boolean",
		default: false,
	});

	pi.registerTool({
		name: "todo",
		label: "Todo",
		description: "Read or replace the visible session todo list.",
		parameters: Type.Object({
			items: Type.Optional(
				Type.Array(
					Type.Object({
						id: Type.Optional(Type.String({ description: "Stable item id." })),
						content: Type.String({ description: "Short description of the step." }),
						status: Type.Optional(
							Type.Union(
								[
									Type.Literal("pending"),
									Type.Literal("in_progress"),
									Type.Literal("done"),
									Type.Literal("blocked"),
								],
								{ description: "Current item status." },
							),
						),
					}),
				),
			),
		}),
		annotations: { readOnlyHint: true },
		executionMode: "sequential",
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			const state = getState(ctx);
			if (params.items !== undefined) {
				try {
					state.todos = normalizeTodoItems(params.items);
				} catch (error) {
					return {
						content: [
							{
								type: "text",
								text: `Invalid todo list: ${error instanceof Error ? error.message : String(error)}`,
							},
						],
						isError: true,
						details: { count: state.todos.length },
					};
				}
				persist(state);
				updateTodoUi(ctx, state.todos);
			}
			return {
				content: [{ type: "text", text: todoText(state.todos) }],
				details: { count: state.todos.length, items: state.todos },
			};
		},
	});

	pi.registerTool({
		name: "ask_user",
		label: "Ask user",
		description:
			"Ask one or more questions and wait for the user's answers. Use concise options, multiple=true for multi-select, and allow_custom=false only when the listed choices are exhaustive.",
		parameters: Type.Object({
			question: Type.Optional(Type.String({ description: "Question for the user; omit when using questions." })),
			header: Type.Optional(Type.String({ description: "Very short label (max 30 characters)." })),
			options: Type.Optional(
				Type.Array(
					Type.Object({
						label: Type.String({ description: "Short choice label." }),
						description: Type.Optional(Type.String({ description: "One-line explanation." })),
					}),
					{ maxItems: 8 },
				),
			),
			multiple: Type.Optional(Type.Boolean({ description: "Allow selecting multiple choices." })),
			allow_custom: Type.Optional(Type.Boolean({ description: "Allow a custom answer." })),
			questions: Type.Optional(
				Type.Array(
					Type.Object({
						header: Type.Optional(Type.String()),
						question: Type.String(),
						options: Type.Optional(
							Type.Array(
								Type.Object({
									label: Type.String(),
									description: Type.Optional(Type.String()),
								}),
							),
						),
						multiple: Type.Optional(Type.Boolean()),
						allow_custom: Type.Optional(Type.Boolean()),
					}),
					{ minItems: 1, maxItems: 8 },
				),
			),
		}),
		annotations: { readOnlyHint: true },
		executionMode: "sequential",
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			if (!ctx.hasUI) {
				return {
					content: [{ type: "text", text: "ask_user is unavailable without an interactive UI." }],
					isError: true,
					details: { answers: [] },
				};
			}
			let questions: ReturnType<typeof normalizeQuestions>;
			try {
				questions = normalizeQuestions(params as Record<string, unknown>);
			} catch (error) {
				return {
					content: [
						{
							type: "text",
							text: `Invalid ask_user request: ${error instanceof Error ? error.message : String(error)}`,
						},
					],
					isError: true,
					details: { answers: [] },
				};
			}
			const answers = await askQuestions(ctx, questions);
			if (!answers) {
				return {
					content: [{ type: "text", text: "The question was dismissed or timed out without an answer." }],
					isError: true,
					details: { questions, answers: [] },
				};
			}
			return {
				content: [{ type: "text", text: redactSecrets(formatAnswers(answers)) }],
				details: { questions, answers },
			};
		},
	});

	pi.registerCommand("plan", {
		description: "Switch to read-only plan mode",
		handler: async (_args, ctx) => enablePlan(ctx, getState(ctx)),
	});

	pi.registerCommand("build", {
		description: "Leave read-only plan mode",
		handler: async (_args, ctx) => disablePlan(ctx, getState(ctx)),
	});

	pi.registerCommand("execute-plan", {
		description: `Read ${CONFIG_DIR_NAME}/plan.md and execute it`,
		handler: async (_args, ctx) => {
			const state = getState(ctx);
			if (!planExists(ctx.cwd)) {
				ctx.ui.notify(`No ${CONFIG_DIR_NAME}/plan.md yet; run /plan first.`, "warning");
				return;
			}
			if (state.planMode) disablePlan(ctx, state);
			await pi.sendUserMessage(
				`Read ${CONFIG_DIR_NAME}/plan.md and execute the plan step by step. Keep todos updated, run the verifier after edits, and report any deviation before changing the plan.`,
			);
		},
	});

	pi.registerCommand("todos", {
		description: "Show the current todo list",
		handler: async (_args, ctx) => {
			const state = getState(ctx);
			await showText(ctx, "Todos", todoText(state.todos));
		},
	});

	pi.registerCommand("import-harness", {
		description: "Preview or copy 1.x harness resources with --apply",
		handler: async (args, ctx) => {
			const source = process.env.SIWAH_HOME
				? join(process.env.SIWAH_HOME, "harness")
				: join(homedir(), ".siwah", "harness");
			if (!existsSync(source)) {
				ctx.ui.notify(`No 1.x harness data found at ${source}.`, "info");
				return;
			}
			const plan = buildHarnessImport(source, getAgentDir());
			const text = formatImportPlan(plan);
			if (!/\s--apply(?:\s|$)/u.test(args)) {
				await showText(ctx, "Import preview (add --apply to copy)", text);
				return;
			}
			const result = applyHarnessImport(plan);
			await showText(ctx, "Harness import", `${text}\n\nCopied ${result.copied}; skipped ${result.skipped}.`);
			ctx.ui.notify(`Imported ${result.copied} harness file(s).`, "info");
		},
	});

	pi.on("session_start", async (_event, ctx) => {
		getState(ctx);
	});

	pi.on("session_tree", async (_event, ctx) => {
		const state = getState(ctx);
		restoreFromBranch(ctx, state);
		if (state.planMode) {
			state.savedTools ??= pi.getActiveTools();
			pi.setActiveTools(state.savedTools.filter((name) => name !== "edit" && name !== "write"));
			setSiwahReadOnly(ctx.sessionManager.getSessionId(), { allowedTools: READ_ONLY_TOOLS });
		} else {
			if (state.savedTools) {
				pi.setActiveTools(state.savedTools);
				state.savedTools = undefined;
			}
			setSiwahReadOnly(ctx.sessionManager.getSessionId());
		}
		updatePlanUi(ctx, state.planMode);
	});

	pi.on("session_shutdown", async (_event, ctx) => {
		const sessionId = ctx.sessionManager.getSessionId();
		setSiwahReadOnly(sessionId);
		states.delete(sessionId);
		ctx.ui.setStatus(PLAN_STATUS_KEY, undefined);
		ctx.ui.setStatus(TODO_STATUS_KEY, undefined);
	});

	pi.on("before_agent_start", async (event, ctx) => {
		if (!getState(ctx).planMode || event.messageType !== "user") return;
		return {
			message: {
				customType: PLAN_CONTEXT,
				content: PLAN_MODE_PROMPT,
				display: false,
			},
		};
	});

	pi.on("context", async (event, ctx) => {
		if (getState(ctx).planMode) return;
		return {
			messages: event.messages.filter(
				(message) => !(message.role === "custom" && message.customType === PLAN_CONTEXT),
			),
		};
	});

	pi.on("turn_end", async (event, ctx) => {
		const state = getState(ctx);
		if (!state.planMode || event.outcome !== "completed" || event.toolResults.length > 0) return;
		const text = assistantText(event.message);
		if (!text) return;
		const path = writePlan(ctx.cwd, text);
		ctx.ui.notify(`Plan saved to ${path}.`, "info");
	});
};

export default siwahWorkflowExtension;
