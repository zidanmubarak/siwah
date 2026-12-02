/** Copy-only importer for 1.x harness resources. Credentials and executable config are skipped. */

import { existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { basename, dirname, extname, join, relative, resolve } from "node:path";
import { redactSecrets } from "../permissions/redact.ts";

const MAX_FILE_BYTES = 1024 * 1024;
const RESERVED_DESTINATIONS = new Set([
	"config.toml",
	"auth.json",
	"mcp.json",
	"tui.json",
	"cron.json",
	"profiles",
	"hooks",
	"subagents",
]);

export type ImportActionKind = "copy" | "skip";

export interface ImportAction {
	kind: ImportActionKind;
	source: string;
	destination?: string;
	reason?: string;
	content?: Buffer;
}

export interface ImportPlan {
	sourceRoot: string;
	destinationRoot: string;
	actions: ImportAction[];
}

function isInside(path: string, root: string): boolean {
	const rel = relative(root, path);
	return rel === "" || (!rel.startsWith("..") && !rel.startsWith("..\\") && !rel.startsWith("../"));
}

function splitFrontmatter(text: string): { body: string; fields: Record<string, string> } {
	if (!text.startsWith("---")) return { body: text, fields: {} };
	const end = text.indexOf("\n---", 3);
	if (end < 0) return { body: text, fields: {} };
	const fields: Record<string, string> = {};
	for (const line of text.slice(3, end).split(/\r?\n/u)) {
		const colon = line.indexOf(":");
		if (colon < 0) continue;
		const key = line.slice(0, colon).trim();
		let value = line.slice(colon + 1).trim();
		if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
			value = value.slice(1, -1);
		}
		if (key && value) fields[key] = value;
	}
	return { body: text.slice(end + 4), fields };
}

function safeText(data: Buffer): string | undefined {
	if (data.includes(0)) return undefined;
	const text = data.toString("utf-8");
	if (text.includes("\uFFFD")) return undefined;
	return text;
}

function containsCredential(data: Buffer): boolean {
	const text = safeText(data);
	return text !== undefined && redactSecrets(text) !== text;
}

function addFile(plan: ImportPlan, source: string, destination: string): void {
	const info = lstatSync(source);
	if (info.isSymbolicLink()) {
		plan.actions.push({ kind: "skip", source, reason: "symlink" });
		return;
	}
	if (!info.isFile()) return;
	if (info.size > MAX_FILE_BYTES) {
		plan.actions.push({ kind: "skip", source, reason: "file is too large" });
		return;
	}
	const content = readFileSync(source);
	if (containsCredential(content)) {
		plan.actions.push({ kind: "skip", source, reason: "contains credential-like text" });
		return;
	}
	if (existsSync(destination)) {
		plan.actions.push({ kind: "skip", source, destination, reason: "destination already exists" });
		return;
	}
	plan.actions.push({ kind: "copy", source, destination, content });
}

function walkFiles(root: string): string[] {
	const files: string[] = [];
	const visit = (directory: string) => {
		for (const entry of readdirSync(directory, { withFileTypes: true })) {
			const path = join(directory, entry.name);
			if (entry.isSymbolicLink()) continue;
			if (entry.isDirectory()) visit(path);
			else if (entry.isFile()) files.push(path);
		}
	};
	visit(root);
	return files.sort();
}

function copySkills(plan: ImportPlan): void {
	const root = join(plan.sourceRoot, "skills");
	if (!existsSync(root)) return;
	for (const file of walkFiles(root)) {
		const rel = relative(root, file);
		const parts = rel.split(/[\\/]/u);
		if (parts.length < 2) {
			plan.actions.push({ kind: "skip", source: file, reason: "outside a skill directory" });
			continue;
		}
		const destination = resolve(plan.destinationRoot, "skills", rel);
		if (!isInside(destination, resolve(plan.destinationRoot, "skills"))) {
			plan.actions.push({ kind: "skip", source: file, reason: "unsafe skill path" });
			continue;
		}
		addFile(plan, file, destination);
	}
}

function copyCommands(plan: ImportPlan): void {
	const root = join(plan.sourceRoot, "commands");
	if (!existsSync(root)) return;
	for (const entry of readdirSync(root, { withFileTypes: true }).sort((left, right) =>
		left.name.localeCompare(right.name),
	)) {
		if (!entry.isFile() || extname(entry.name).toLowerCase() !== ".md") continue;
		const source = join(root, entry.name);
		if (existsSync(source) && lstatSync(source).isSymbolicLink()) {
			plan.actions.push({ kind: "skip", source, reason: "symlink" });
			continue;
		}
		const data = readFileSync(source);
		const text = safeText(data);
		if (text === undefined) {
			plan.actions.push({ kind: "skip", source, reason: "not UTF-8 text" });
			continue;
		}
		if (containsCredential(data)) {
			plan.actions.push({ kind: "skip", source, reason: "contains credential-like text" });
			continue;
		}
		const { fields } = splitFrontmatter(text);
		const rawName = (fields.name ?? basename(entry.name, ".md")).trim().replace(/^\/+/u, "");
		const name = rawName.replace(/[^A-Za-z0-9._-]/gu, "-");
		if (!name) {
			plan.actions.push({ kind: "skip", source, reason: "invalid command name" });
			continue;
		}
		const destination = resolve(plan.destinationRoot, "prompts", `${name}.md`);
		if (!isInside(destination, resolve(plan.destinationRoot, "prompts"))) {
			plan.actions.push({ kind: "skip", source, reason: "unsafe command path" });
			continue;
		}
		if (existsSync(destination)) {
			plan.actions.push({ kind: "skip", source, destination, reason: "destination already exists" });
			continue;
		}
		plan.actions.push({ kind: "copy", source, destination, content: Buffer.from(text, "utf-8") });
	}
}

function copyGuidance(plan: ImportPlan): void {
	const root = join(plan.sourceRoot, "tool_guidance");
	if (!existsSync(root)) return;
	const parts: string[] = [];
	for (const entry of readdirSync(root, { withFileTypes: true }).sort((left, right) =>
		left.name.localeCompare(right.name),
	)) {
		if (!entry.isFile() || extname(entry.name).toLowerCase() !== ".md") continue;
		const source = join(root, entry.name);
		if (lstatSync(source).isSymbolicLink()) continue;
		const data = readFileSync(source);
		if (containsCredential(data)) {
			plan.actions.push({ kind: "skip", source, reason: "contains credential-like text" });
			continue;
		}
		const text = safeText(data);
		if (text !== undefined) parts.push(text.trim());
	}
	if (parts.length === 0) return;
	const destination = join(plan.destinationRoot, "APPEND_SYSTEM.md");
	if (existsSync(destination)) {
		plan.actions.push({ kind: "skip", source: root, destination, reason: "destination already exists" });
		return;
	}
	plan.actions.push({
		kind: "copy",
		source: root,
		destination,
		content: Buffer.from(`## Imported siwah 1.x tool guidance\n\n${parts.join("\n\n")}\n`, "utf-8"),
	});
}

/** Build a dry-run plan. Nothing is written. */
export function buildHarnessImport(sourceRoot: string, destinationRoot: string): ImportPlan {
	const plan: ImportPlan = {
		sourceRoot: resolve(sourceRoot),
		destinationRoot: resolve(destinationRoot),
		actions: [],
	};
	if (!existsSync(plan.sourceRoot)) return plan;
	for (const name of RESERVED_DESTINATIONS) {
		const path = join(plan.sourceRoot, name);
		if (existsSync(path)) {
			plan.actions.push({
				kind: "skip",
				source: path,
				reason:
					name === "profiles" || name === "hooks" || name === "subagents"
						? `${name} are not imported`
						: "credentials/configuration are not imported",
			});
		}
	}
	copySkills(plan);
	copyCommands(plan);
	copyGuidance(plan);
	const system = join(plan.sourceRoot, "prompts", "system.md");
	if (existsSync(system)) {
		plan.actions.push({
			kind: "skip",
			source: system,
			reason: "1.x system prompt uses template placeholders; merge it manually",
		});
	}
	return plan;
}

/** Apply a plan. Rechecks destination existence and never overwrites a file. */
export function applyHarnessImport(plan: ImportPlan): { copied: number; skipped: number } {
	let copied = 0;
	let skipped = 0;
	for (const action of plan.actions) {
		if (action.kind === "skip" || !action.destination || action.content === undefined) {
			skipped++;
			continue;
		}
		const destination = resolve(action.destination);
		if (!isInside(destination, plan.destinationRoot) || existsSync(destination)) {
			skipped++;
			continue;
		}
		mkdirSync(dirname(destination), { recursive: true });
		writeFileSync(destination, action.content, { mode: 0o644 });
		copied++;
	}
	return { copied, skipped };
}

export function formatImportPlan(plan: ImportPlan): string {
	if (plan.actions.length === 0) return "No importable 1.x harness data found.";
	const lines = [`Source: ${plan.sourceRoot}`, `Destination: ${plan.destinationRoot}`, ""];
	for (const action of plan.actions) {
		if (action.kind === "copy") {
			lines.push(`copy  ${action.source} -> ${action.destination}`);
		} else {
			lines.push(`skip  ${action.source}${action.reason ? ` (${action.reason})` : ""}`);
		}
	}
	return lines.join("\n");
}
