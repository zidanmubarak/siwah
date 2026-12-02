/** Per-session permission controller and approval prompts. */

import { getAgentDir } from "../../config.ts";
import { DEFAULT_PERMISSIONS, loadPermissionsConfig, normalizeMode } from "./config.ts";
import { PathGuard } from "./path-guard.ts";
import { evaluatePermission } from "./policy.ts";
import { redactSecrets } from "./redact.ts";
import type {
	PermissionResult,
	PermissionsConfig,
	ReadOnlyPolicy,
	SiwahPermissionUi,
	ToolPermissionRequest,
} from "./types.ts";

const APPROVAL_OPTIONS = ["Allow once", "Allow for session", "Always allow", "Deny"] as const;

function preview(request: ToolPermissionRequest): string {
	const command = typeof request.input.command === "string" ? request.input.command : undefined;
	const path = typeof request.input.path === "string" ? request.input.path : undefined;
	if (command) return redactSecrets(command);
	if (path) return redactSecrets(path);
	const json = JSON.stringify(request.input);
	return redactSecrets(json.length > 400 ? `${json.slice(0, 400)}...` : json);
}

export class SiwahPermissionController {
	readonly sessionId: string;
	readonly cwd: string;
	private readonly guard: PathGuard;
	private readonly approvals = new Set<string>();
	private readonly ui: SiwahPermissionUi | undefined;
	private config: PermissionsConfig;

	constructor(options: {
		sessionId: string;
		cwd: string;
		agentDir: string;
		config: PermissionsConfig;
		ui?: SiwahPermissionUi;
	}) {
		this.sessionId = options.sessionId;
		this.cwd = options.cwd;
		this.config = options.config;
		this.ui = options.ui;
		this.guard = new PathGuard(options.cwd, options.agentDir, options.config);
	}

	get mode() {
		return this.config.mode;
	}

	setMode(mode: PermissionsConfig["mode"]): void {
		this.config = { ...this.config, mode };
	}

	cycleMode(): PermissionsConfig["mode"] {
		const next = this.config.mode === "ask" ? "auto-edit" : this.config.mode === "auto-edit" ? "yolo" : "ask";
		this.setMode(next);
		return next;
	}

	async authorize(request: ToolPermissionRequest, readOnly?: ReadOnlyPolicy): Promise<PermissionResult> {
		const result = evaluatePermission(
			{ toolName: request.toolName, input: request.input, cwd: this.cwd },
			this.config,
			this.guard,
			this.approvals,
			readOnly,
		);
		if (result.decision === "allow") return { allow: true, decision: "allow" };
		if (result.decision === "deny") {
			return { allow: false, decision: "deny", reason: result.reason ?? "Blocked by siwah permission policy" };
		}

		if (!this.ui?.hasUI) {
			return {
				allow: false,
				decision: "ask",
				reason: `Permission required for ${request.toolName}, but no interactive UI is available.`,
			};
		}

		const title = [
			`siwah permission (${this.config.mode})`,
			`tool: ${request.toolName}`,
			`request: ${preview(request)}`,
			request.parentToolCallId ? `parent: ${request.parentToolCallId}` : undefined,
			"Allow this call?",
		]
			.filter((line): line is string => typeof line === "string")
			.join("\n");

		let choice: string | undefined;
		try {
			choice = await this.ui.select(title, [...APPROVAL_OPTIONS], {
				blockedKind: "permission",
				...(this.ui.signal ? { signal: this.ui.signal } : {}),
			});
		} catch (error) {
			return {
				allow: false,
				decision: "ask",
				reason: `Permission prompt failed: ${redactSecrets(error instanceof Error ? error.message : String(error))}`,
			};
		}

		if (choice === "Allow once") return { allow: true, decision: "allow" };
		if (choice === "Allow for session") {
			this.approvals.add(result.key);
			return { allow: true, decision: "allow" };
		}
		if (choice === "Always allow") {
			this.approvals.add(`${request.toolName}:*`);
			return { allow: true, decision: "allow" };
		}
		return { allow: false, decision: "ask", reason: "Denied by user" };
	}
}

const controllers = new Map<string, SiwahPermissionController>();
const readOnlySessions = new Map<string, ReadOnlyPolicy>();

/** Enable or disable the core read-only policy for a session. */
export function setSiwahReadOnly(sessionId: string, policy?: ReadOnlyPolicy): void {
	if (policy) readOnlySessions.set(sessionId, policy);
	else readOnlySessions.delete(sessionId);
}

function defaultConfig(): PermissionsConfig {
	const agentDir = getAgentDir();
	let config = DEFAULT_PERMISSIONS;
	try {
		config = loadPermissionsConfig(agentDir);
	} catch {
		config = DEFAULT_PERMISSIONS;
	}
	const envMode = normalizeMode(process.env.SIWAH_PERMISSION_MODE);
	return envMode ? { ...config, mode: envMode } : config;
}

export function registerSiwahPermissionController(options: {
	sessionId: string;
	cwd: string;
	agentDir?: string;
	config: PermissionsConfig;
	ui?: SiwahPermissionUi;
}): SiwahPermissionController {
	const controller = new SiwahPermissionController({
		sessionId: options.sessionId,
		cwd: options.cwd,
		agentDir: options.agentDir ?? getAgentDir(),
		config: options.config,
		ui: options.ui,
	});
	controllers.set(options.sessionId, controller);
	return controller;
}

export function getSiwahPermissionController(sessionId: string): SiwahPermissionController | undefined {
	return controllers.get(sessionId);
}

export function unregisterSiwahPermissionController(sessionId: string): void {
	controllers.delete(sessionId);
	readOnlySessions.delete(sessionId);
}

function getOrCreateController(request: ToolPermissionRequest): SiwahPermissionController {
	const existing = controllers.get(request.sessionId);
	if (existing) return existing;
	return registerSiwahPermissionController({
		sessionId: request.sessionId,
		cwd: request.cwd,
		config: defaultConfig(),
	});
}

/** Called by AgentSession after every tool_call handler has seen and possibly mutated the input. */
export async function authorizeSiwahToolCall(request: ToolPermissionRequest): Promise<PermissionResult> {
	try {
		return await getOrCreateController(request).authorize(request, readOnlySessions.get(request.sessionId));
	} catch (error) {
		return {
			allow: false,
			decision: "ask",
			reason: `Permission check failed: ${redactSecrets(error instanceof Error ? error.message : String(error))}`,
		};
	}
}
