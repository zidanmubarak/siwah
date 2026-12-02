/** Whole-file and hunk undo built on the shadow-git checkpoint history. */

import { chmodSync, existsSync, lstatSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { redactSecrets } from "../permissions/redact.ts";
import { CheckpointError, type CheckpointFile, type CheckpointManager, type CheckpointRecord } from "./checkpoints.ts";

const MAX_BYTES = 512 * 1024;
const MAX_PATCH = 24_000;
const MAX_HUNKS = 200;

export class UndoUnavailable extends Error {}
export class UndoConflict extends UndoUnavailable {}

export interface UndoPreview {
	diff: string;
	hunks: string[];
}

export interface UndoResult {
	backup: CheckpointRecord | null;
}

function isUniformCrlf(data: Buffer): boolean {
	if (!data.includes("\r\n")) return false;
	return !data.toString("utf-8").replace(/\r\n/gu, "").includes("\n");
}

function toCrlf(data: Buffer): Buffer {
	return Buffer.from(data.toString("utf-8").replace(/\r\n|\r|\n/gu, "\r\n"), "utf-8");
}

function equalBytes(left: Buffer | null, right: Buffer | null): boolean {
	if (left === null || right === null) return left === right;
	return left.equals(right);
}

function equalWithCrlf(left: Buffer | null, right: Buffer | null): boolean {
	if (left === null || right === null) return left === right;
	if (left.equals(right)) return true;
	if (!isUniformCrlf(left) || !right.includes("\n") || right.includes("\r")) return false;
	return toCrlf(right).equals(left);
}

/** Parse a unified diff into its preamble and individual hunks. */
function parseHunks(diff: string): { preamble: string; hunks: string[] } {
	const diffLines = diff.split(/(?<=\n)/u);
	const firstHunk = diffLines.findIndex((line) => line.startsWith("@@ "));
	if (firstHunk < 0) return { preamble: diff, hunks: [] };
	const preamble = diffLines.slice(0, firstHunk).join("");
	const hunks: string[] = [];
	let current: string[] = [];
	for (const line of diffLines.slice(firstHunk)) {
		if (line.startsWith("@@ ") && current.length > 0) {
			hunks.push(current.join(""));
			current = [];
		}
		current.push(line);
	}
	if (current.length > 0) hunks.push(current.join(""));
	return { preamble, hunks };
}

function isText(data: Buffer): boolean {
	try {
		new TextDecoder("utf-8", { fatal: true }).decode(data);
		return !data.includes(0);
	} catch {
		return false;
	}
}

function assertSafePatch(value: string): string {
	if (redactSecrets(value) !== value) {
		throw new UndoUnavailable("This inverse patch cannot be displayed in full safely.");
	}
	return value;
}

/** One reviewed file change between two checkpoints. */
export class SelectedUndo {
	readonly manager: CheckpointManager;
	readonly path: string;
	readonly before: CheckpointFile | null;
	readonly after: CheckpointFile | null;
	readonly diff: string;

	private constructor(
		manager: CheckpointManager,
		path: string,
		before: CheckpointFile | null,
		after: CheckpointFile | null,
		diff: string,
	) {
		this.manager = manager;
		this.path = path;
		this.before = before;
		this.after = after;
		this.diff = diff;
	}

	static async load(
		manager: CheckpointManager,
		path: string,
		baseCommit: string,
		endCommit: string,
	): Promise<SelectedUndo> {
		const before = await manager.readFile(baseCommit, path);
		const after = await manager.readFile(endCommit, path);
		if (before && after && before.mode !== after.mode) {
			throw new UndoUnavailable("File mode changes require a checkpoint rewind.");
		}
		if ((before && !isText(before.data)) || (after && !isText(after.data))) {
			throw new UndoUnavailable("Selected undo requires UTF-8 text.");
		}
		if (equalBytes(before?.data ?? null, after?.data ?? null)) {
			throw new UndoUnavailable("There is no supported content change to undo.");
		}
		if ((before === null) !== (after === null)) {
			const changes = await manager.nameStatus(baseCommit, endCommit);
			const normalized = path.replace(/\\/gu, "/");
			const moved = changes.find(
				(change) =>
					(change.status.startsWith("R") || change.status.startsWith("C")) &&
					(change.path === normalized || change.oldPath === normalized),
			);
			if (moved) throw new UndoUnavailable("Rename and copy changes require a checkpoint rewind.");
		}
		const diff = await manager.diff(endCommit, baseCommit, path);
		if (diff.includes("GIT binary patch") || diff.includes("Binary files")) {
			throw new UndoUnavailable("Selected undo requires UTF-8 text.");
		}
		const parsed = parseHunks(diff);
		if (parsed.hunks.length > MAX_HUNKS) {
			throw new UndoUnavailable("This file has too many hunks for selected undo.");
		}
		assertSafePatch(diff);
		return new SelectedUndo(manager, path, before, after, diff);
	}

	preview(hunk?: number): UndoPreview {
		const parsed = parseHunks(this.diff);
		if (hunk === undefined) {
			return { diff: assertSafePatch(this.diff), hunks: parsed.hunks };
		}
		const selected = parsed.hunks[hunk];
		if (!selected) throw new UndoUnavailable("This hunk is no longer available.");
		const diff = assertSafePatch(`${parsed.preamble}${selected}`);
		if (diff.length > MAX_PATCH) throw new UndoUnavailable("This inverse patch is too large to display.");
		return { diff, hunks: parsed.hunks };
	}

	async apply(hunk?: number): Promise<UndoResult> {
		const backup = await this.manager.snapshot("before selected undo", { allowEmpty: true });
		if (!backup) throw new UndoUnavailable("A backup checkpoint could not be created.");
		try {
			if (hunk === undefined) {
				await this.applyWholeFile();
			} else {
				await this.applyHunk(hunk);
			}
			return { backup };
		} catch (error) {
			if (error instanceof UndoUnavailable || error instanceof CheckpointError) throw error;
			throw new UndoConflict("This file changed. Open a new undo preview.");
		}
	}

	private targetPath(): string {
		// readFile validated the path and its guard; the manager exposes the same validation here.
		const target = this.manager.resolveFilePath(this.path);
		if (existsSync(target) && lstatSync(target).isSymbolicLink()) {
			throw new UndoUnavailable("Selected undo does not follow links.");
		}
		return target;
	}

	private async applyWholeFile(): Promise<void> {
		const target = this.targetPath();
		const live = existsSync(target) ? readFileSync(target) : null;
		const expected = this.after?.data ?? null;
		if (!equalWithCrlf(live, expected)) {
			throw new UndoConflict("The file differs from the turn checkpoint. Try undoing an untouched hunk.");
		}
		if (this.before === null) {
			unlinkSync(target);
			return;
		}
		const parent = dirname(target);
		if (!existsSync(parent)) throw new UndoUnavailable("The original directory no longer exists.");
		const data = live && isUniformCrlf(live) ? toCrlf(this.before.data) : this.before.data;
		if (data.length > MAX_BYTES) throw new UndoUnavailable("This file is too large for selected undo.");
		writeFileSync(target, data);
		try {
			chmodSync(target, this.before.mode);
		} catch {
			// Windows has no POSIX mode bits.
		}
	}

	private async applyHunk(hunk: number): Promise<void> {
		if (this.before === null || this.after === null) {
			throw new UndoUnavailable("Hunk undo requires an existing modified file.");
		}
		const target = this.targetPath();
		if (!existsSync(target)) throw new UndoConflict("This file changed. Open a new undo preview.");
		const live = readFileSync(target);
		if (live.length > MAX_BYTES) throw new UndoUnavailable("This file is too large for hunk undo.");
		const parsed = parseHunks(this.diff);
		const selected = parsed.hunks[hunk];
		if (!selected) throw new UndoUnavailable("This hunk is no longer available.");
		const rawPatch = assertSafePatch(`${parsed.preamble}${selected}`);
		if (rawPatch.length > MAX_PATCH) throw new UndoUnavailable("This inverse patch is too large.");
		const temporaryLf = isUniformCrlf(live);
		const patch = temporaryLf ? rawPatch.replace(/\r\n/gu, "\n") : rawPatch;
		const original = live;
		try {
			if (temporaryLf) {
				writeFileSync(target, Buffer.from(original.toString("utf-8").replace(/\r\n/gu, "\n"), "utf-8"));
			}
			await this.manager.applyPatch(patch);
			if (temporaryLf) {
				const result = readFileSync(target);
				writeFileSync(target, toCrlf(result));
			}
		} catch (error) {
			// A failed check or apply must not leave the temporary LF conversion behind.
			try {
				writeFileSync(target, original);
			} catch {
				// Keep the original error.
			}
			if (error instanceof CheckpointError) {
				throw new UndoConflict("The hunk overlaps later edits or matching text is ambiguous.");
			}
			throw error;
		}
	}
}
