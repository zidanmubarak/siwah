/** Verifier-in-the-loop: discover and run project checks, compare failures, detect flakiness. */

import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { getShellConfig, killProcessTree } from "../../utils/shell.ts";
import { redactSecrets } from "../permissions/redact.ts";

const MAX_OUTPUT_BYTES = 1024 * 1024;
const DEFAULT_TIMEOUT_MS = 120_000;
const DEFAULT_KEEP_OUTPUT = 6_000;
const DEFAULT_MAX_REPAIRS = 3;

export type VerifyStatus = "passed" | "failed" | "unavailable" | "flaky";

export interface VerifyCommand {
	name: string;
	command: string;
}

export interface VerifyCommandResult {
	name: string;
	command: string;
	ok: boolean;
	exitCode: number | null;
	durationMs: number;
	timedOut: boolean;
	flaky: boolean;
	output: string;
	denied: boolean;
	executionError: boolean;
	failureFingerprint: string | null;
}

export interface VerifyReport {
	status: VerifyStatus;
	commands: VerifyCommandResult[];
	summary: string;
}

export interface VerifierOptions {
	workspace: string;
	sessionId: string;
	authorize: (command: VerifyCommand) => Promise<{ allow: boolean; reason?: string }>;
	signal?: AbortSignal;
	timeoutMs?: number;
	keepOutputChars?: number;
	retryFlaky?: boolean;
	maxRepairSteps?: number;
	commands?: VerifyCommand[];
}

function incomplete(command: VerifyCommandResult): boolean {
	return (
		command.denied ||
		command.timedOut ||
		command.executionError ||
		(!command.ok &&
			(command.exitCode === null ||
				command.exitCode === 126 ||
				command.exitCode === 127 ||
				command.exitCode === 9009))
	);
}

function failureIdentity(command: VerifyCommandResult): string {
	return [
		command.name,
		command.command,
		command.exitCode ?? "null",
		command.timedOut ? "timeout" : "",
		command.failureFingerprint ?? command.output,
	].join("\u0000");
}

function trimOutput(value: string, limit: number): string {
	if (value.length <= limit) return value.trim();
	return `... output truncated; showing the tail ...\n${value.slice(-limit).trim()}`;
}

function hasCommand(name: string): boolean {
	try {
		execFileSync(process.platform === "win32" ? "where" : "which", [name], {
			stdio: "ignore",
			timeout: 5_000,
		});
		return true;
	} catch {
		return false;
	}
}

function pythonExecutable(): string | null {
	for (const candidate of process.platform === "win32" ? ["python", "py"] : ["python3", "python"]) {
		if (hasCommand(candidate)) return candidate;
	}
	return null;
}

function pythonHasModule(python: string, module: string): boolean {
	try {
		execFileSync(python, ["-c", `import ${module}`], { stdio: "ignore", timeout: 10_000 });
		return true;
	} catch {
		return false;
	}
}

function hasPythonProject(workspace: string): boolean {
	if (existsSync(join(workspace, "pyproject.toml")) || existsSync(join(workspace, "setup.py"))) return true;
	try {
		return readdirSync(workspace).some((entry) => entry.endsWith(".py"));
	} catch {
		return false;
	}
}

function readFileSafe(path: string): Record<string, unknown> | null {
	try {
		const parsed: unknown = JSON.parse(readFileSync(path, "utf-8"));
		return typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)
			? (parsed as Record<string, unknown>)
			: null;
	} catch {
		return null;
	}
}

function jsRunner(workspace: string): string {
	const candidate =
		existsSync(join(workspace, "bun.lock")) || existsSync(join(workspace, "bun.lockb"))
			? "bun"
			: existsSync(join(workspace, "pnpm-lock.yaml"))
				? "pnpm"
				: existsSync(join(workspace, "yarn.lock"))
					? "yarn"
					: "npm";
	return hasCommand(candidate) ? candidate : "npm";
}

/** Auto-detect the project's test, lint, and typecheck commands. */
export function detectCommands(workspace: string): VerifyCommand[] {
	const commands: VerifyCommand[] = [];
	const python = hasPythonProject(workspace) ? pythonExecutable() : null;
	if (python) {
		if (pythonHasModule(python, "pytest")) {
			commands.push({ name: "test", command: `"${python}" -m pytest -q` });
		}
		if (pythonHasModule(python, "ruff")) {
			commands.push({ name: "lint", command: `"${python}" -m ruff check .` });
		}
		if (hasCommand("pyright")) {
			commands.push({ name: "typecheck", command: "pyright" });
		}
	}
	const packageJson = readFileSafe(join(workspace, "package.json"));
	if (packageJson) {
		const scripts =
			typeof packageJson.scripts === "object" && packageJson.scripts !== null
				? (packageJson.scripts as Record<string, unknown>)
				: {};
		const runner = jsRunner(workspace);
		for (const name of ["test", "lint", "typecheck", "type-check"]) {
			if (typeof scripts[name] === "string") {
				commands.push({ name, command: `${runner} run ${name}` });
			}
		}
	}
	if (existsSync(join(workspace, "go.mod")) && hasCommand("go")) {
		commands.push({ name: "test", command: "go test ./..." });
		commands.push({ name: "lint", command: "go vet ./..." });
	}
	if (existsSync(join(workspace, "Cargo.toml")) && hasCommand("cargo")) {
		commands.push({ name: "test", command: "cargo test" });
	}
	const seen = new Set<string>();
	return commands.filter((command) => {
		if (seen.has(command.name)) return false;
		seen.add(command.name);
		return true;
	});
}

/** Parse the `[commands]` table of verify.toml. Unknown tables and fields are ignored. */
export function parseVerifyToml(text: string): VerifyCommand[] {
	const commands: VerifyCommand[] = [];
	let section = "";
	for (const rawLine of text.split(/\r?\n/u)) {
		const line = rawLine.trim();
		if (!line || line.startsWith("#")) continue;
		const sectionMatch = /^\[([^\]]+)\]$/u.exec(line);
		if (sectionMatch) {
			section = sectionMatch[1].trim();
			continue;
		}
		if (section !== "commands") continue;
		const match = /^([A-Za-z0-9_.-]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|'([^']*)')\s*(?:#.*)?$/u.exec(line);
		if (!match) continue;
		const name = match[1];
		let value: string;
		if (match[2] !== undefined) {
			try {
				value = JSON.parse(`"${match[2]}"`) as string;
			} catch {
				continue;
			}
		} else {
			value = match[3] ?? "";
		}
		if (value.trim()) commands.push({ name, command: value });
	}
	return commands;
}

function loadVerifyCommands(workspace: string): VerifyCommand[] {
	const path = join(workspace, "verify.toml");
	if (!existsSync(path)) return [];
	try {
		return parseVerifyToml(readFileSync(path, "utf-8"));
	} catch {
		return [];
	}
}

interface ShellResult {
	stdout: string;
	stderr: string;
	code: number | null;
	timedOut: boolean;
	executionError: boolean;
}

function executeShell(
	command: string,
	options: { cwd: string; timeoutMs: number; signal?: AbortSignal },
): Promise<ShellResult> {
	return new Promise((resolveRun) => {
		if (options.signal?.aborted) {
			resolveRun({ stdout: "", stderr: "aborted", code: null, timedOut: true, executionError: false });
			return;
		}
		let shell: string;
		let args: string[];
		let transport: "argv" | "stdin";
		try {
			const config = getShellConfig();
			shell = config.shell;
			args = config.args;
			transport = config.commandTransport ?? "argv";
		} catch (error) {
			resolveRun({
				stdout: "",
				stderr: error instanceof Error ? error.message : String(error),
				code: null,
				timedOut: false,
				executionError: true,
			});
			return;
		}
		const child = spawn(shell, transport === "stdin" ? args : [...args, command], {
			cwd: options.cwd,
			env: process.env,
			stdio: [transport === "stdin" ? "pipe" : "ignore", "pipe", "pipe"],
			windowsHide: true,
			detached: process.platform !== "win32",
		});
		let stdout = "";
		let stderr = "";
		let outputBytes = 0;
		let timedOut = false;
		let settled = false;
		const append = (target: "stdout" | "stderr", chunk: Buffer | string) => {
			const text = typeof chunk === "string" ? chunk : chunk.toString("utf-8");
			outputBytes += Buffer.byteLength(text);
			if (outputBytes > MAX_OUTPUT_BYTES) {
				if (child.pid) killProcessTree(child.pid);
				return;
			}
			if (target === "stdout") stdout += text;
			else stderr += text;
		};
		child.stdout?.on("data", (chunk: Buffer | string) => append("stdout", chunk));
		child.stderr?.on("data", (chunk: Buffer | string) => append("stderr", chunk));
		if (transport === "stdin") {
			child.stdin?.on("error", () => {});
			child.stdin?.end(command);
		}
		const finish = (code: number | null, executionError = false) => {
			if (settled) return;
			settled = true;
			clearTimeout(timeout);
			options.signal?.removeEventListener("abort", onAbort);
			resolveRun({ stdout, stderr, code, timedOut, executionError });
		};
		const timeout = setTimeout(() => {
			timedOut = true;
			if (child.pid) killProcessTree(child.pid);
		}, options.timeoutMs);
		const onAbort = () => {
			timedOut = true;
			if (child.pid) killProcessTree(child.pid);
		};
		options.signal?.addEventListener("abort", onAbort, { once: true });
		child.on("error", (error) => {
			stderr += error.message;
			finish(null, true);
		});
		child.on("close", (code) => finish(code));
	});
}

/** Run the project verifier and compare the result with an optional pre-edit baseline. */
export class Verifier {
	private readonly commands: VerifyCommand[];
	private readonly timeoutMs: number;
	private readonly keepOutputChars: number;
	private readonly retryFlaky: boolean;
	readonly maxRepairSteps: number;
	private readonly options: VerifierOptions;

	constructor(options: VerifierOptions) {
		this.options = options;
		const configured = loadVerifyCommands(options.workspace);
		this.commands = options.commands ?? (configured.length > 0 ? configured : detectCommands(options.workspace));
		this.timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
		this.keepOutputChars = options.keepOutputChars ?? DEFAULT_KEEP_OUTPUT;
		this.retryFlaky = options.retryFlaky ?? true;
		this.maxRepairSteps = options.maxRepairSteps ?? DEFAULT_MAX_REPAIRS;
	}

	get available(): boolean {
		return this.commands.length > 0;
	}

	commandList(): VerifyCommand[] {
		return [...this.commands];
	}

	async run(signal?: AbortSignal): Promise<VerifyReport> {
		if (this.commands.length === 0) {
			return {
				status: "unavailable",
				commands: [],
				summary: "Verifier: unavailable (no test, lint, or typecheck command detected)",
			};
		}
		const results: VerifyCommandResult[] = [];
		for (const command of this.commands) {
			if (signal?.aborted) break;
			let result = await this.runOne(command, signal);
			if (!result.ok && command.name === "test" && this.retryFlaky && !incomplete(result) && !signal?.aborted) {
				const retry = await this.runOne(command, signal);
				if (retry.ok) {
					retry.flaky = true;
					retry.output = `First run failed; the retry passed. The test is likely flaky.\n${retry.output}`;
					result = retry;
				}
			}
			results.push(result);
		}
		if (signal?.aborted) {
			return {
				status: "unavailable",
				commands: results,
				summary: "Verifier: aborted",
			};
		}
		const status: VerifyStatus = results.some((result) => !result.ok && !result.flaky)
			? "failed"
			: results.some((result) => result.flaky)
				? "flaky"
				: "passed";
		return { status, commands: results, summary: summarize(results, status) };
	}

	private async runOne(command: VerifyCommand, signal?: AbortSignal): Promise<VerifyCommandResult> {
		const started = performance.now();
		const authorization = await this.options.authorize(command);
		if (!authorization.allow) {
			return {
				name: command.name,
				command: command.command,
				ok: false,
				exitCode: null,
				durationMs: Math.round(performance.now() - started),
				timedOut: false,
				flaky: false,
				output: authorization.reason ?? "Verifier shell command denied",
				denied: true,
				executionError: false,
				failureFingerprint: null,
			};
		}
		const abortSignal = signal ?? this.options.signal;
		const result = await executeShell(command.command, {
			cwd: this.options.workspace,
			timeoutMs: this.timeoutMs,
			...(abortSignal ? { signal: abortSignal } : {}),
		});
		const combined = [result.stdout, result.stderr].filter(Boolean).join("\n");
		const output = redactSecrets(trimOutput(combined, this.keepOutputChars));
		return {
			name: command.name,
			command: command.command,
			ok: result.code === 0 && !result.timedOut,
			exitCode: result.code,
			durationMs: Math.round(performance.now() - started),
			timedOut: result.timedOut,
			flaky: false,
			output,
			denied: false,
			executionError: result.executionError,
			failureFingerprint: createHash("sha256")
				.update(result.stdout + result.stderr)
				.digest("hex"),
		};
	}
}

export function newFailures(report: VerifyReport, baseline: VerifyReport | null): VerifyCommandResult[] {
	const failures = report.commands.filter((command) => !command.ok && !command.flaky);
	if (!baseline || baseline.status === "unavailable") return failures;
	const previous = new Set(
		baseline.commands.filter((command) => !command.ok && !command.flaky && !incomplete(command)).map(failureIdentity),
	);
	return failures.filter((command) => incomplete(command) || !previous.has(failureIdentity(command)));
}

export function hasPreExistingFailures(report: VerifyReport, baseline: VerifyReport | null): boolean {
	if (!baseline || baseline.status === "unavailable") return false;
	return (
		newFailures(report, baseline).length === 0 && report.commands.some((command) => !command.ok && !command.flaky)
	);
}

function summarize(results: VerifyCommandResult[], status: VerifyStatus): string {
	const lines = [`Verifier: ${status}`];
	for (const result of results) {
		let label = result.ok ? "PASS" : result.timedOut ? "TIMEOUT" : "FAIL";
		if (result.denied) label = "DENIED (not run)";
		if (result.flaky) label = "FLAKY";
		lines.push(`- ${result.name}: ${label} (exit ${result.exitCode}, ${(result.durationMs / 1000).toFixed(2)}s)`);
	}
	for (const result of results) {
		if (result.ok && !result.flaky) continue;
		lines.push(`\n[${result.name}] $ ${result.command}`);
		if (result.output) lines.push(result.output);
	}
	return lines.join("\n").slice(0, 12_000);
}
