/** Workspace, secret-path, and protected-path checks for siwah tool arguments. */

import { existsSync, realpathSync } from "node:fs";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";
import { getDocsPath, getExamplesPath, getPackageDir, getReadmePath } from "../../config.ts";
import { expandHome } from "./config.ts";
import { matchesAnyGlob } from "./glob.ts";
import type { PermissionsConfig } from "./types.ts";

const SECRET_NAMES = new Set([
	".env",
	".git-credentials",
	".netrc",
	"_netrc",
	"credentials.json",
	"id_rsa",
	"id_dsa",
	"id_ecdsa",
	"id_ed25519",
]);

const SECRET_COMPONENTS = new Set([".ssh", "mcp-auth"]);

export interface PathCheck {
	allowed: boolean;
	reason?: string;
	resolved?: string;
}

function caseFold(path: string): string {
	return process.platform === "win32" ? path.toLowerCase() : path;
}

function inside(path: string, root: string): boolean {
	const relativePath = relative(caseFold(root), caseFold(path));
	return relativePath === "" || (!relativePath.startsWith("..") && !isAbsolute(relativePath));
}

/** Resolve a possibly non-existent path to a real path through its nearest existing ancestor. */
export function resolveRealPath(path: string): string {
	const absolute = resolve(path);
	let current = absolute;
	const missing: string[] = [];
	while (!existsSync(current)) {
		const parent = dirname(current);
		if (parent === current) break;
		missing.unshift(basename(current));
		current = parent;
	}
	try {
		return resolve(realpathSync.native(current), ...missing);
	} catch {
		return absolute;
	}
}

function secretName(name: string): boolean {
	const lower = name.toLowerCase();
	return SECRET_NAMES.has(lower) || lower.startsWith(".env") || SECRET_COMPONENTS.has(lower);
}

export class PathGuard {
	private readonly workspace: string;
	private readonly agentDir: string;
	private readonly readRoots: string[];
	private readonly writeRoots: string[];
	private readonly protectedRoots: string[];
	private readonly denyPaths: string[];

	constructor(cwd: string, agentDir: string, config: Pick<PermissionsConfig, "denyPaths">) {
		this.workspace = resolveRealPath(resolve(cwd));
		this.agentDir = resolveRealPath(resolve(agentDir));
		this.readRoots = [
			this.workspace,
			this.agentDir,
			resolve(getReadmePath()),
			resolve(getDocsPath()),
			resolve(getExamplesPath()),
		];
		this.writeRoots = [this.workspace];
		const packageDir = resolve(getPackageDir());
		this.protectedRoots = [
			join(packageDir, "src", "siwah", "permissions"),
			join(packageDir, "dist", "siwah", "permissions"),
			join(packageDir, "src", "siwah", "network.ts"),
			join(this.agentDir, "permissions.json"),
		];
		this.denyPaths = config.denyPaths;
	}

	/** Expand a user path and resolve it absolutely. */
	resolveInput(value: string): string {
		const expanded = expandHome(value);
		return isAbsolute(expanded) ? resolve(expanded) : resolve(this.workspace, expanded);
	}

	/** True when a literal path is inside the workspace but resolves outside it through a link. */
	isEscapingWorkspace(value: string): boolean {
		const absolute = this.resolveInput(value);
		if (!inside(absolute, this.workspace)) return false;
		return !inside(resolveRealPath(absolute), this.workspace);
	}

	isSecret(value: string): boolean {
		const absolute = this.resolveInput(value);
		const real = resolveRealPath(absolute);
		return (
			this.secretParts(absolute) ||
			this.secretParts(real) ||
			this.matchesDenyGlob(absolute) ||
			this.matchesDenyGlob(real)
		);
	}

	private secretParts(path: string): boolean {
		const normalized = path.replace(/\\/gu, "/");
		const parts = normalized.split("/").filter(Boolean);
		if (parts.some((part) => secretName(part))) return true;
		if (
			parts.some((part, index) => part.toLowerCase() === ".aws" && parts[index + 1]?.toLowerCase() === "credentials")
		) {
			return true;
		}
		if (
			parts.some((part, index) => part.toLowerCase() === ".config" && parts[index + 1]?.toLowerCase() === "gcloud")
		) {
			return true;
		}
		if (inside(path, this.agentDir)) {
			const child = relative(this.agentDir, path).replace(/\\/gu, "/");
			if (
				child === "auth.json" ||
				child === "models.json" ||
				child.endsWith("-debug.log") ||
				child.startsWith("mcp-auth") ||
				child.startsWith("siwah-checkpoints") ||
				child.startsWith("sessions/") ||
				child === "state.db" ||
				child.startsWith("state.db-") ||
				child.startsWith("state-recovery-")
			) {
				return true;
			}
		}
		return false;
	}

	private matchesDenyGlob(path: string): boolean {
		const normalized = path.replace(/\\/gu, "/");
		const workspaceRelative = relative(this.workspace, path).replace(/\\/gu, "/");
		return (
			matchesAnyGlob(normalized, this.denyPaths, true) ||
			(!workspaceRelative.startsWith("..") && matchesAnyGlob(workspaceRelative, this.denyPaths, true))
		);
	}

	check(value: string, write: boolean): PathCheck {
		if (!value || value.includes("\0")) return { allowed: false, reason: "Invalid path" };
		const absolute = this.resolveInput(value);
		const real = resolveRealPath(absolute);

		if (this.isSecret(absolute) || this.isSecret(real)) {
			return { allowed: false, reason: `Blocked secret-like path: ${value}`, resolved: absolute };
		}
		for (const protectedRoot of this.protectedRoots) {
			if (write && (inside(absolute, protectedRoot) || inside(real, protectedRoot))) {
				return { allowed: false, reason: `Protected siwah security path: ${value}`, resolved: absolute };
			}
		}
		const roots = write ? this.writeRoots : this.readRoots;
		// Both the literal path and its real path must stay inside a root, so a symlink or
		// junction inside the workspace cannot carry a read or write outside it.
		if (!roots.some((root) => inside(absolute, root)) || !roots.some((root) => inside(real, root))) {
			return {
				allowed: false,
				reason: write ? `Path is outside the workspace: ${value}` : `Read is outside allowed roots: ${value}`,
				resolved: absolute,
			};
		}
		return { allowed: true, resolved: real };
	}
}
