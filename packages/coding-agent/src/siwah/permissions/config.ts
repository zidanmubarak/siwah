/** Default deny list and loading of siwah's permission configuration. */

import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import type { PermissionDecision, PermissionMode, PermissionRule, PermissionsConfig } from "./types.ts";

export const DEFAULT_DENY_PATHS = [
	".env",
	"**/.env",
	".env*",
	"**/.env*",
	"**/.ssh/**",
	"**/id_rsa",
	"**/id_ed25519",
	"**/id_ecdsa",
	"**/id_dsa",
	"**/.aws/credentials",
	"**/.config/gcloud/**",
	"**/credentials.json",
	"**/.git-credentials",
	"**/.netrc",
	"**/_netrc",
];

export const DEFAULT_PERMISSIONS: PermissionsConfig = {
	mode: "ask",
	rules: [],
	denyPaths: [...DEFAULT_DENY_PATHS],
};

const MODES = new Set<PermissionMode>(["ask", "auto-edit", "yolo"]);
const DECISIONS = new Set<PermissionDecision>(["allow", "ask", "deny"]);

export class PermissionsConfigError extends Error {}

export function expandHome(path: string): string {
	if (path === "~") return homedir();
	if (path.startsWith("~/") || path.startsWith("~\\")) return resolve(homedir(), path.slice(2));
	return path;
}

function asString(value: unknown): string | undefined {
	return typeof value === "string" && value.length > 0 ? value : undefined;
}

function parseRule(value: unknown, index: number): PermissionRule {
	if (typeof value !== "object" || value === null || Array.isArray(value)) {
		throw new PermissionsConfigError(`rules[${index}] must be an object`);
	}
	const record = value as Record<string, unknown>;
	const decision = asString(record.decision) as PermissionDecision | undefined;
	if (!decision || !DECISIONS.has(decision)) {
		throw new PermissionsConfigError(`rules[${index}].decision must be allow, ask, or deny`);
	}
	const tool = asString(record.tool);
	const path = asString(record.path);
	const command = asString(record.command);
	if (!tool && !path && !command) {
		throw new PermissionsConfigError(`rules[${index}] needs tool, path, or command`);
	}
	return { decision, ...(tool ? { tool } : {}), ...(path ? { path } : {}), ...(command ? { command } : {}) };
}

/** Read a permissions.json file. Unknown fields are ignored so older files keep loading. */
export function parsePermissionsConfig(
	value: unknown,
	base: PermissionsConfig = DEFAULT_PERMISSIONS,
): PermissionsConfig {
	if (typeof value !== "object" || value === null || Array.isArray(value)) {
		throw new PermissionsConfigError("permissions config must be an object");
	}
	const record = value as Record<string, unknown>;
	const mode = asString(record.mode);
	if (mode !== undefined && !MODES.has(mode as PermissionMode)) {
		throw new PermissionsConfigError("mode must be ask, auto-edit, or yolo");
	}
	const rules: PermissionRule[] = [];
	if (record.rules !== undefined) {
		if (!Array.isArray(record.rules)) throw new PermissionsConfigError("rules must be an array");
		for (const [index, rule] of record.rules.entries()) rules.push(parseRule(rule, index));
	}
	const denyPaths: string[] = [...base.denyPaths];
	if (record.denyPaths !== undefined) {
		if (!Array.isArray(record.denyPaths) || record.denyPaths.some((entry) => typeof entry !== "string")) {
			throw new PermissionsConfigError("denyPaths must be an array of strings");
		}
		for (const entry of record.denyPaths) {
			const path = entry.trim();
			if (path && !denyPaths.includes(path)) denyPaths.push(path);
		}
	}
	return { mode: (mode as PermissionMode | undefined) ?? base.mode, rules, denyPaths };
}

/** Load the global permissions file. A missing file keeps the defaults; an invalid file throws. */
export function loadPermissionsConfig(agentDir: string, filePath?: string): PermissionsConfig {
	const candidate = filePath ?? process.env.SIWAH_PERMISSIONS_FILE ?? join(agentDir, "permissions.json");
	if (!existsSync(candidate)) return DEFAULT_PERMISSIONS;
	let text: string;
	try {
		text = readFileSync(candidate, "utf-8");
	} catch (error) {
		throw new PermissionsConfigError(`Cannot read ${candidate}: ${error instanceof Error ? error.message : error}`);
	}
	let parsed: unknown;
	try {
		parsed = JSON.parse(text);
	} catch (error) {
		throw new PermissionsConfigError(
			`Invalid JSON in ${candidate}: ${error instanceof Error ? error.message : error}`,
		);
	}
	return parsePermissionsConfig(parsed);
}

export function normalizeMode(value: string | undefined): PermissionMode | undefined {
	return value && MODES.has(value as PermissionMode) ? (value as PermissionMode) : undefined;
}
