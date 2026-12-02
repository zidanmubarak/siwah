/** Shared types for siwah's application-level permission layer. */

export type PermissionMode = "ask" | "auto-edit" | "yolo";
export type PermissionDecision = "allow" | "ask" | "deny";
export type PermissionKind = "read" | "write" | "bash" | "network" | "user";

export interface PermissionRule {
	tool?: string;
	path?: string;
	command?: string;
	decision: PermissionDecision;
}

/** Enforced while plan mode is active: reads and explicit tools only. */
export interface ReadOnlyPolicy {
	allowedTools: ReadonlySet<string>;
}

export interface PermissionsConfig {
	mode: PermissionMode;
	rules: PermissionRule[];
	denyPaths: string[];
}

export interface ToolPermissionRequest {
	sessionId: string;
	cwd: string;
	toolName: string;
	toolCallId: string;
	input: Record<string, unknown>;
	parentToolCallId?: string;
}

export interface PermissionDecisionResult {
	decision: PermissionDecision;
	kind: PermissionKind;
	/** Stable key used for session approvals. */
	key: string;
	reason?: string;
}

export interface PermissionResult {
	allow: boolean;
	reason?: string;
	decision: PermissionDecision;
}

export interface SiwahPermissionUi {
	hasUI: boolean;
	signal?: AbortSignal;
	select(
		title: string,
		options: string[],
		opts?: { blockedKind?: "permission"; signal?: AbortSignal },
	): Promise<string | undefined>;
	notify?(message: string, type?: "info" | "warning" | "error"): void;
}
