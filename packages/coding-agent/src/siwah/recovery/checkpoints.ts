/** Shadow-git checkpoints for the workspace, kept outside the project's own `.git`. */

import { execFile } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, isAbsolute, join, relative, resolve } from "node:path";
import { promisify } from "node:util";
import { DEFAULT_PERMISSIONS } from "../permissions/config.ts";
import { PathGuard } from "../permissions/path-guard.ts";
import type { PermissionsConfig } from "../permissions/types.ts";

const runFile = promisify(execFile);

const EXCLUDED_DIRECTORIES = [
	".git",
	".pi",
	".siwah",
	".siwah-next",
	".tmp-live",
	"node_modules",
	".venv",
	"venv",
	"dist",
	"build",
	"target",
	"__pycache__",
	".pytest_cache",
	".ruff_cache",
	".mypy_cache",
	".next",
	"coverage",
];

const CREDENTIAL_GLOBS = [
	"**/.env",
	"**/.env*",
	"**/.ssh",
	"**/.ssh/**",
	"**/.aws/credentials",
	"**/.config/gcloud",
	"**/.config/gcloud/**",
	"**/.git-credentials",
	"**/.netrc",
	"**/_netrc",
	"**/id_rsa",
	"**/id_dsa",
	"**/id_ecdsa",
	"**/id_ed25519",
	"**/credentials.json",
];

const MAX_GIT_OUTPUT = 32 * 1024 * 1024;

export interface CheckpointRecord {
	id: string;
	commit: string;
	label: string;
	createdAt: number;
}

export interface CheckpointState {
	sessionId: string;
	records: CheckpointRecord[];
}

export interface CheckpointFile {
	data: Buffer;
	mode: number;
}

export interface CheckpointManagerOptions {
	workspace: string;
	sessionId: string;
	agentDir: string;
	/** Override the checkpoint root, used by tests. */
	rootDir?: string;
	permissions?: Pick<PermissionsConfig, "denyPaths">;
}

export class CheckpointError extends Error {}

function gitEnvironment(): NodeJS.ProcessEnv {
	const environment: NodeJS.ProcessEnv = {};
	for (const [key, value] of Object.entries(process.env)) {
		if (!key.toUpperCase().startsWith("GIT_")) environment[key] = value;
	}
	environment.GIT_TERMINAL_PROMPT = "0";
	return environment;
}

function safeSessionName(sessionId: string): string {
	const readable = sessionId.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 48) || "session";
	const digest = createHash("sha256").update(sessionId).digest("hex").slice(0, 8);
	return `${readable}-${digest}`;
}

function isInside(path: string, root: string): boolean {
	const rel = relative(root, path);
	return rel === "" || (!rel.startsWith("..") && !isAbsolute(rel));
}

/** Manage one shadow repository for one session. The project's `.git` is never used. */
export class CheckpointManager {
	readonly workspace: string;
	readonly sessionId: string;
	readonly gitDir: string;
	readonly rootDir: string;
	private readonly statePath: string;
	private readonly agentDir: string;
	private readonly pathGuard: PathGuard;
	private readonly credentialIncludes: string[];
	private readonly credentialExcludes: string[];
	private enabled = true;
	private ready = false;
	private queue: Promise<unknown> = Promise.resolve();
	private records: CheckpointRecord[] = [];

	constructor(options: CheckpointManagerOptions) {
		this.workspace = resolve(options.workspace);
		this.sessionId = options.sessionId;
		this.agentDir = resolve(options.agentDir);
		this.rootDir = options.rootDir ?? join(this.agentDir, "siwah-checkpoints", safeSessionName(options.sessionId));
		this.gitDir = join(this.rootDir, "repo.git");
		this.statePath = join(this.rootDir, "state.json");
		this.pathGuard = new PathGuard(this.workspace, this.agentDir, options.permissions ?? DEFAULT_PERMISSIONS);
		this.credentialIncludes = CREDENTIAL_GLOBS.map((glob) => `:(glob,icase)${glob}`);
		this.credentialExcludes = this.credentialIncludes.map((path) => path.replace(":(", ":(exclude,"));
		const agentRelative = relative(this.workspace, this.agentDir);
		if (agentRelative && !agentRelative.startsWith("..") && !isAbsolute(agentRelative)) {
			const literal = `:(literal)${agentRelative.replace(/\\/gu, "/")}`;
			this.credentialIncludes.push(literal);
			this.credentialExcludes.push(literal.replace(":(", ":(exclude,"));
		}
		this.records = this.loadRecords();
	}

	get isEnabled(): boolean {
		return this.enabled;
	}

	get isReady(): boolean {
		return this.ready;
	}

	list(): CheckpointRecord[] {
		return [...this.records];
	}

	/** Create the shadow repo and its static configuration. Returns false when git is unavailable. */
	async ensure(): Promise<boolean> {
		if (!this.enabled) return false;
		if (this.ready) return true;
		try {
			mkdirSync(this.rootDir, { recursive: true });
			if (!existsSync(this.gitDir)) {
				await runFile("git", ["init", "--bare", this.gitDir], {
					cwd: this.workspace,
					env: gitEnvironment(),
					windowsHide: true,
					timeout: 30_000,
				});
			}
			await this.git(["config", "core.bare", "false"]);
			await this.git(["config", "core.worktree", this.workspace]);
			await this.git(["config", "core.autocrlf", "false"]);
			await this.git(["config", "user.name", "siwah"]);
			await this.git(["config", "user.email", "siwah@localhost"]);
			const excludePath = join(this.gitDir, "info", "exclude");
			mkdirSync(dirname(excludePath), { recursive: true });
			const existing = existsSync(excludePath) ? readFileSync(excludePath, "utf-8") : "";
			const installed = new Set(existing.split(/\r?\n/u));
			const missing = EXCLUDED_DIRECTORIES.filter((entry) => !installed.has(entry));
			if (missing.length > 0) {
				const prefix = existing && !existing.endsWith("\n") ? "\n" : "";
				writeFileSync(excludePath, `${existing}${prefix}${missing.join("\n")}\n`, "utf-8");
			}
			this.ready = true;
		} catch {
			this.enabled = false;
			this.ready = false;
		}
		return this.ready;
	}

	/** Record the non-ignored workspace state. Returns null when nothing changed. */
	async snapshot(label: string, options: { allowEmpty?: boolean } = {}): Promise<CheckpointRecord | null> {
		if (!(await this.ensure())) return null;
		return this.withLock(async () => {
			try {
				const tracked = await this.git(["ls-files", "--cached", "-z", "--", ...this.credentialIncludes], {
					capture: true,
				});
				if (tracked.stdout.length > 0) {
					// A previous checkpoint captured a credential path. Do not extend that history.
					return null;
				}
				await this.git(["add", "-A", "--", ".", ...this.credentialExcludes], { timeout: 60_000 });
				const staged = await this.git(["diff", "--cached", "--quiet"], { check: false });
				if (staged.code === 0 && !options.allowEmpty) return null;
				const commitArgs = ["commit", "--no-gpg-sign", "-m", label || "checkpoint"];
				if (options.allowEmpty) commitArgs.splice(1, 0, "--allow-empty");
				await this.git(commitArgs);
				const head = await this.git(["rev-parse", "HEAD"], { capture: true });
				const record: CheckpointRecord = {
					id: `cp_${randomUUID()}`,
					commit: head.stdout.trim(),
					label,
					createdAt: Date.now(),
				};
				if (!record.commit) return null;
				this.records.push(record);
				this.saveRecords();
				return record;
			} catch {
				// Checkpoints are best-effort. A failed shadow operation must not block a tool.
				this.enabled = false;
				return null;
			}
		});
	}

	async initial(): Promise<CheckpointRecord | null> {
		return this.snapshot("initial", { allowEmpty: true });
	}

	/**
	 * The latest turn runs from the last `initial` record to the last file-changing
	 * record after it. `baseId` selects an earlier turn by checkpoint id.
	 */
	turnRange(baseId?: string): { start: CheckpointRecord; end: CheckpointRecord } | null {
		let anchorIndex = -1;
		for (let index = this.records.length - 1; index >= 0; index--) {
			const record = this.records[index];
			if (record.label === "initial" && (!baseId || record.id === baseId || record.id.startsWith(baseId))) {
				anchorIndex = index;
				break;
			}
		}
		if (anchorIndex < 0) return null;
		let endIndex = anchorIndex;
		for (let index = anchorIndex + 1; index < this.records.length; index++) {
			const record = this.records[index];
			if (record.label === "initial") break;
			if (/^(?:write|edit|bash|powershell|task):/u.test(record.label)) endIndex = index;
		}
		if (endIndex === anchorIndex) return null;
		return { start: this.records[anchorIndex], end: this.records[endIndex] };
	}

	/** Restore a checkpoint. All target paths pass the workspace path guard first. */
	async restore(recordOrCommit: CheckpointRecord | string): Promise<void> {
		if (!(await this.ensure())) throw new CheckpointError("Checkpoints are unavailable.");
		const commit = typeof recordOrCommit === "string" ? recordOrCommit : recordOrCommit.commit;
		await this.withLock(async () => {
			const valid = await this.git(["cat-file", "-e", `${commit}^{commit}`], { check: false });
			if (valid.code !== 0) throw new CheckpointError(`Unknown checkpoint: ${commit}`);
			const tree = await this.git(["ls-tree", "-r", "-z", "--name-only", commit], { capture: true });
			for (const path of tree.stdout.split("\0")) {
				if (path) this.assertSafePath(path);
			}
			const tracked = await this.git(["ls-files", "--cached", "-z", "--", ...this.credentialIncludes], {
				capture: true,
			});
			if (tracked.stdout.length > 0) {
				throw new CheckpointError("Cannot restore a checkpoint that tracks private files.");
			}
			await this.git(["reset", "--hard", commit], { timeout: 60_000 });
		});
	}

	/** Unified diff between two checkpoints. */
	async diff(baseCommit: string, endCommit: string, path?: string): Promise<string> {
		const gitPath = path ? relative(this.workspace, this.assertSafePath(path)).replace(/\\/gu, "/") : undefined;
		const args = [
			"diff",
			"--no-ext-diff",
			"--no-color",
			"--unified=3",
			baseCommit,
			endCommit,
			"--",
			...(gitPath ? [gitPath] : []),
		];
		const result = await this.git(args, { capture: true, timeout: 30_000 });
		return result.stdout;
	}

	/** Apply a unified patch to the worktree, using the shadow repository. */
	async applyPatch(patch: string): Promise<void> {
		if (!(await this.ensure())) throw new CheckpointError("Checkpoints are unavailable.");
		const patchDir = join(this.rootDir, "patches");
		mkdirSync(patchDir, { recursive: true });
		const patchPath = join(patchDir, `${randomUUID()}.patch`);
		writeFileSync(patchPath, patch, "utf-8");
		try {
			await this.git(["apply", "--check", "--whitespace=nowarn", patchPath]);
			await this.git(["apply", "--whitespace=nowarn", patchPath]);
		} finally {
			try {
				rmSync(patchPath, { force: true });
			} catch {
				// A stale patch file is harmless; the checkpoint root is not user data.
			}
		}
	}

	/** Worktree differences from a checkpoint, used before a restore confirmation. */
	async worktreeDiff(commit: string): Promise<string> {
		const result = await this.git(["diff", "--no-ext-diff", "--no-color", "--unified=3", commit, "--"], {
			capture: true,
			timeout: 30_000,
		});
		return result.stdout;
	}

	async nameStatus(
		baseCommit: string,
		endCommit: string,
	): Promise<Array<{ status: string; path: string; oldPath?: string }>> {
		const result = await this.git(["diff", "--name-status", "-z", baseCommit, endCommit, "--"], {
			capture: true,
		});
		const entries = result.stdout.split("\0");
		const changes: Array<{ status: string; path: string; oldPath?: string }> = [];
		for (let index = 0; index < entries.length; index++) {
			const status = entries[index];
			if (!status) continue;
			const path = entries[index + 1];
			if (!path) break;
			if (status.startsWith("R") || status.startsWith("C")) {
				const oldPath = path;
				const newPath = entries[index + 2];
				if (!newPath) break;
				changes.push({ status, path: newPath, oldPath });
				index += 2;
				continue;
			}
			changes.push({ status, path });
			index++;
		}
		return changes;
	}

	/** Read a regular file blob from a checkpoint. */
	async readFile(commit: string, path: string): Promise<CheckpointFile | null> {
		const gitPath = relative(this.workspace, this.assertSafePath(path)).replace(/\\/gu, "/");
		const tree = await this.git(["ls-tree", "--full-tree", "-z", commit, "--", gitPath], { capture: true });
		const row = tree.stdout.split("\0")[0];
		if (!row) return null;
		const tab = row.indexOf("\t");
		if (tab < 0) throw new CheckpointError("The checkpoint file entry is invalid.");
		const [mode, type, oid] = row.slice(0, tab).split(" ");
		if (tab < 0 || type !== "blob" || (mode !== "100644" && mode !== "100755")) {
			throw new CheckpointError("Selected undo requires regular file snapshots.");
		}
		const size = await this.git(["cat-file", "-s", oid], { capture: true });
		if (Number(size.stdout.trim()) > 512 * 1024) {
			throw new CheckpointError("This checkpoint file is too large for selected undo.");
		}
		const data = await this.gitBuffer(["cat-file", "blob", oid]);
		return { data, mode: Number.parseInt(mode, 8) & 0o777 };
	}

	getGitDirPath(): string {
		return this.gitDir;
	}

	/** Validate a checkpoint path and return its absolute workspace path. */
	resolveFilePath(path: string): string {
		return this.assertSafePath(path);
	}

	private assertSafePath(path: string): string {
		const posix = path.replace(/\\/gu, "/");
		if (
			!posix ||
			posix.startsWith("/") ||
			/^[a-z]:/iu.test(posix) ||
			posix.includes("\0") ||
			posix.split("/").some((part) => !part || part === "." || part === "..")
		) {
			throw new CheckpointError("Selected undo requires a regular workspace file.");
		}
		const parts = posix.split("/");
		if (
			parts.some((part) => {
				const lower = part.toLowerCase();
				return lower === ".git" || lower === ".pi" || lower === ".siwah" || lower === ".siwah-next";
			})
		) {
			throw new CheckpointError("Selected undo requires a regular workspace file.");
		}
		const absolute = resolve(this.workspace, ...parts);
		if (!isInside(absolute, this.workspace) || !this.pathGuard.check(absolute, true).allowed) {
			throw new CheckpointError("Selected undo is denied by the workspace policy.");
		}
		return absolute;
	}

	private async withLock<T>(operation: () => Promise<T>): Promise<T> {
		const previous = this.queue;
		let release: () => void = () => {};
		this.queue = new Promise<void>((resolveQueue) => {
			release = resolveQueue;
		});
		await previous;
		try {
			return await operation();
		} finally {
			release();
		}
	}

	private async git(
		args: string[],
		options: { capture?: boolean; check?: boolean; timeout?: number } = {},
	): Promise<{ code: number; stdout: string }> {
		try {
			const result = await runFile("git", ["--git-dir", this.gitDir, "--work-tree", this.workspace, ...args], {
				cwd: this.workspace,
				env: gitEnvironment(),
				encoding: "utf-8",
				maxBuffer: MAX_GIT_OUTPUT,
				timeout: options.timeout ?? 30_000,
				windowsHide: true,
			});
			return { code: 0, stdout: options.capture ? result.stdout : "" };
		} catch (error) {
			const code = typeof error === "object" && error !== null && "code" in error ? Number(error.code) : 1;
			if (options.check === false) {
				const stdout =
					typeof error === "object" && error !== null && "stdout" in error
						? String((error as { stdout?: unknown }).stdout ?? "")
						: "";
				return { code, stdout: options.capture ? stdout : "" };
			}
			throw new CheckpointError(`git ${args[0] ?? "command"} failed with exit ${code}`);
		}
	}

	private async gitBuffer(args: string[]): Promise<Buffer> {
		try {
			const result = await runFile("git", ["--git-dir", this.gitDir, "--work-tree", this.workspace, ...args], {
				cwd: this.workspace,
				env: gitEnvironment(),
				encoding: "buffer",
				maxBuffer: MAX_GIT_OUTPUT,
				timeout: 30_000,
				windowsHide: true,
			});
			return Buffer.from(result.stdout);
		} catch {
			throw new CheckpointError("The selected checkpoint cannot be read.");
		}
	}

	private loadRecords(): CheckpointRecord[] {
		if (!existsSync(this.statePath)) return [];
		try {
			const parsed = JSON.parse(readFileSync(this.statePath, "utf-8")) as Partial<CheckpointState>;
			if (!Array.isArray(parsed.records)) return [];
			return parsed.records.filter(
				(record): record is CheckpointRecord =>
					typeof record === "object" &&
					record !== null &&
					typeof record.id === "string" &&
					typeof record.commit === "string" &&
					typeof record.label === "string" &&
					typeof record.createdAt === "number",
			);
		} catch {
			return [];
		}
	}

	private saveRecords(): void {
		mkdirSync(dirname(this.statePath), { recursive: true });
		writeFileSync(
			this.statePath,
			JSON.stringify({ sessionId: this.sessionId, records: this.records } satisfies CheckpointState, null, 2),
			"utf-8",
		);
	}
}
