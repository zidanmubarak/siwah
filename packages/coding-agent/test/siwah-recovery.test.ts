import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { CheckpointManager, type CheckpointRecord } from "../src/siwah/recovery/checkpoints.ts";
import { SelectedUndo, UndoConflict, UndoUnavailable } from "../src/siwah/recovery/selected-undo.ts";

const tempDirs: string[] = [];

function tempDir(prefix: string): string {
	const dir = mkdtempSync(join(tmpdir(), prefix));
	tempDirs.push(dir);
	return dir;
}

function git(cwd: string, args: string[]): string {
	return execFileSync("git", ["-C", cwd, ...args], { encoding: "utf-8" }).trim();
}

afterEach(() => {
	for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe("shadow checkpoint manager", () => {
	let workspace: string;
	let agentDir: string;
	let manager: CheckpointManager;

	beforeEach(() => {
		workspace = tempDir("siwah-checkpoint-ws-");
		agentDir = tempDir("siwah-checkpoint-agent-");
		manager = new CheckpointManager({
			workspace,
			agentDir,
			sessionId: "ses_checkpoint_test",
			rootDir: join(agentDir, "checkpoints"),
		});
	});

	it("restores exact file bytes and removes files added later", async () => {
		writeFileSync(join(workspace, "a.txt"), "one\n");
		const initial = await manager.initial();
		expect(initial).not.toBeNull();
		if (!initial) return;

		writeFileSync(join(workspace, "a.txt"), "two\n");
		writeFileSync(join(workspace, "b.txt"), "new\n");
		const second = await manager.snapshot("write:call-1");
		expect(second).not.toBeNull();
		if (!second) return;

		writeFileSync(join(workspace, "a.txt"), "three\n");
		await manager.restore(initial);

		expect(readFileSync(join(workspace, "a.txt"), "utf-8")).toBe("one\n");
		expect(() => readFileSync(join(workspace, "b.txt"))).toThrow();
		expect(manager.list().map((record) => record.label)).toEqual(["initial", "write:call-1"]);
	});

	it("does not modify the user's Git index or stash", async () => {
		git(workspace, ["init", "-q"]);
		git(workspace, ["config", "user.name", "test"]);
		git(workspace, ["config", "user.email", "test@example.com"]);
		git(workspace, ["config", "core.autocrlf", "false"]);
		writeFileSync(join(workspace, "tracked.txt"), "tracked\n");
		git(workspace, ["add", "tracked.txt"]);
		const index = readFileSync(join(workspace, ".git", "index"));

		const initial = await manager.initial();
		expect(initial).not.toBeNull();
		if (!initial) return;
		writeFileSync(join(workspace, "tracked.txt"), "changed\n");
		await manager.snapshot("edit:call-1");
		writeFileSync(join(workspace, "tracked.txt"), "later\n");
		await manager.restore(initial);

		expect(readFileSync(join(workspace, ".git", "index")).equals(index)).toBe(true);
		expect(readFileSync(join(workspace, "tracked.txt"), "utf-8")).toBe("tracked\n");
	});

	it("excludes credentials and ignored directories from snapshots", async () => {
		mkdirSync(join(workspace, "node_modules"));
		writeFileSync(join(workspace, "node_modules", "dep.txt"), "ignored\n");
		writeFileSync(join(workspace, ".env"), "TOKEN=secret\n");
		writeFileSync(join(workspace, "main.ts"), "export {};\n");
		const initial = await manager.initial();
		expect(initial).not.toBeNull();
		if (!initial) return;

		const tracked = git(manager.getGitDirPath(), ["ls-tree", "-r", "--name-only", initial.commit]);
		expect(tracked).toContain("main.ts");
		expect(tracked).not.toContain(".env");
		expect(tracked).not.toContain("node_modules");
	});

	it("records an empty initial snapshot and turn ranges", async () => {
		const initial = await manager.initial();
		expect(initial).not.toBeNull();
		if (!initial) return;
		writeFileSync(join(workspace, "one.txt"), "one\n");
		const edit = await manager.snapshot("edit:call-1");
		expect(edit).not.toBeNull();
		if (!edit) return;
		writeFileSync(join(workspace, "two.txt"), "two\n");
		await manager.snapshot("write:call-2");
		const range = manager.turnRange();
		expect(range?.start.id).toBe(initial.id);
		expect(range?.end.label).toBe("write:call-2");
	});

	it("leaves an existing user stash untouched", async () => {
		git(workspace, ["init", "-q"]);
		git(workspace, ["config", "user.name", "test"]);
		git(workspace, ["config", "user.email", "test@example.com"]);
		git(workspace, ["config", "core.autocrlf", "false"]);
		writeFileSync(join(workspace, "tracked.txt"), "tracked\n");
		git(workspace, ["add", "tracked.txt"]);
		git(workspace, ["commit", "-q", "-m", "base"]);
		writeFileSync(join(workspace, "tracked.txt"), "stashed\n");
		git(workspace, ["stash", "push", "-q", "-m", "user stash"]);
		const stash = git(workspace, ["rev-parse", "refs/stash"]);
		const index = readFileSync(join(workspace, ".git", "index"));

		const initial = await manager.initial();
		if (!initial) throw new Error("initial checkpoint failed");
		writeFileSync(join(workspace, "tracked.txt"), "checkpoint change\n");
		await manager.snapshot("edit:call-1");
		await manager.restore(initial);

		expect(git(workspace, ["rev-parse", "refs/stash"])).toBe(stash);
		expect(readFileSync(join(workspace, ".git", "index")).equals(index)).toBe(true);
	});
});

describe("selected undo", () => {
	let workspace: string;
	let agentDir: string;
	let manager: CheckpointManager;
	let initial: CheckpointRecord;
	let changed: CheckpointRecord;

	beforeEach(async () => {
		workspace = tempDir("siwah-undo-ws-");
		agentDir = tempDir("siwah-undo-agent-");
		manager = new CheckpointManager({
			workspace,
			agentDir,
			sessionId: "ses_undo_test",
			rootDir: join(agentDir, "checkpoints"),
		});
		const original = Array.from({ length: 31 }, (_, index) => `line ${index + 1}\r\n`).join("");
		writeFileSync(join(workspace, "selected.txt"), original);
		const start = await manager.initial();
		if (!start) throw new Error("initial checkpoint failed");
		initial = start;
		const changedText = original
			.replace("line 6\r\n", "first change\r\n")
			.replace("line 23\r\n", "second change\r\n");
		writeFileSync(join(workspace, "selected.txt"), changedText);
		const end = await manager.snapshot("edit:call-1");
		if (!end) throw new Error("edit checkpoint failed");
		changed = end;
	});

	it("preserves CRLF and disjoint local edits for a hunk undo", async () => {
		const later = `local edit\r\n${readFileSync(join(workspace, "selected.txt"), "utf-8").replace("line 30\r\n", "later work\r\n")}`;
		writeFileSync(join(workspace, "selected.txt"), later);
		const undo = await SelectedUndo.load(manager, "selected.txt", initial.commit, changed.commit);
		const preview = undo.preview(0);
		expect(preview.diff).toContain("+line 6");
		expect(preview.diff).not.toContain("second change");

		await undo.apply(0);
		const current = readFileSync(join(workspace, "selected.txt"), "utf-8");
		expect(current).toContain("local edit\r\n");
		expect(current).toContain("line 6\r\n");
		expect(current).toContain("second change\r\n");
		expect(current).toContain("later work\r\n");
	});

	it("refuses to overwrite a whole file that changed after the preview", async () => {
		const undo = await SelectedUndo.load(manager, "selected.txt", initial.commit, changed.commit);
		writeFileSync(join(workspace, "selected.txt"), "manual edit\r\n");
		await expect(undo.apply(undefined)).rejects.toBeInstanceOf(UndoConflict);
		expect(readFileSync(join(workspace, "selected.txt"), "utf-8")).toBe("manual edit\r\n");
	});

	it("rejects a binary change without offering an undo", async () => {
		writeFileSync(join(workspace, "binary.bin"), Buffer.from([0, 1, 2, 3]));
		const before = await manager.snapshot("write:binary-1");
		if (!before) throw new Error("binary initial checkpoint failed");
		writeFileSync(join(workspace, "binary.bin"), Buffer.from([0, 9, 2, 3]));
		const after = await manager.snapshot("write:binary-2");
		if (!after) throw new Error("binary edit checkpoint failed");
		await expect(SelectedUndo.load(manager, "binary.bin", before.commit, after.commit)).rejects.toBeInstanceOf(
			UndoUnavailable,
		);
	});

	it("refuses an overlapping hunk edit and leaves the live file intact", async () => {
		const undo = await SelectedUndo.load(manager, "selected.txt", initial.commit, changed.commit);
		const text = readFileSync(join(workspace, "selected.txt"), "utf-8").replace("first change", "overlapping edit");
		writeFileSync(join(workspace, "selected.txt"), text);
		await expect(undo.apply(0)).rejects.toBeInstanceOf(UndoConflict);
		expect(readFileSync(join(workspace, "selected.txt"), "utf-8")).toBe(text);
	});
});
