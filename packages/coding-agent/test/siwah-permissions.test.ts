import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { getReadmePath } from "../src/config.ts";
import { isCatastrophicCommand, isReadOnlyCommand } from "../src/siwah/permissions/command.ts";
import { DEFAULT_PERMISSIONS, parsePermissionsConfig } from "../src/siwah/permissions/config.ts";
import {
	authorizeSiwahToolCall,
	registerSiwahPermissionController,
	setSiwahReadOnly,
	unregisterSiwahPermissionController,
} from "../src/siwah/permissions/controller.ts";
import { PathGuard } from "../src/siwah/permissions/path-guard.ts";
import { evaluatePermission } from "../src/siwah/permissions/policy.ts";
import { redactSecrets, redactToolResult } from "../src/siwah/permissions/redact.ts";
import type { PermissionsConfig } from "../src/siwah/permissions/types.ts";

const tempDirs: string[] = [];

function tempDir(): string {
	const dir = mkdtempSync(join(tmpdir(), "siwah-permissions-"));
	tempDirs.push(dir);
	return dir;
}

function config(overrides: Partial<PermissionsConfig> = {}): PermissionsConfig {
	return { ...DEFAULT_PERMISSIONS, ...overrides };
}

function guard(workspace: string, agentDir: string, overrides: Partial<PermissionsConfig> = {}): PathGuard {
	return new PathGuard(workspace, agentDir, config(overrides));
}

afterEach(() => {
	for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe("siwah path guard", () => {
	let workspace: string;
	let outside: string;
	let agentDir: string;

	beforeEach(() => {
		workspace = join(tempDir(), "workspace");
		outside = join(tempDir(), "outside");
		agentDir = join(tempDir(), "agent");
		mkdirSync(workspace, { recursive: true });
		mkdirSync(outside, { recursive: true });
		mkdirSync(agentDir, { recursive: true });
		writeFileSync(join(workspace, ".env"), "TOKEN=secret\n");
		writeFileSync(join(workspace, "README.md"), "ok\n");
		writeFileSync(join(agentDir, "auth.json"), "{}");
		writeFileSync(join(outside, "secret.txt"), "outside\n");
	});

	it("allows workspace reads and blocks traversal", () => {
		const pathGuard = guard(workspace, agentDir);
		expect(pathGuard.check("README.md", false).allowed).toBe(true);
		expect(pathGuard.check("../outside/secret.txt", false).allowed).toBe(false);
		expect(pathGuard.check("../outside", true).allowed).toBe(false);
	});

	it("blocks secret names, agent credentials, and case variants", () => {
		const pathGuard = guard(workspace, agentDir);
		for (const path of [
			".env",
			".ENV",
			".env.local",
			".envrc",
			"../outside/secret.txt",
			join(agentDir, "auth.json"),
			join(agentDir, "models.json"),
			join(agentDir, "siwah-debug.log"),
		]) {
			expect(pathGuard.check(path, false).allowed, path).toBe(false);
		}
		expect(pathGuard.isSecret(".SSH/id_rsa")).toBe(true);
		expect(pathGuard.isSecret("src/credentials.json")).toBe(true);
		expect(pathGuard.isSecret("src/main.ts")).toBe(false);
		expect(pathGuard.check(join(agentDir, "permissions.json"), true).allowed).toBe(false);
	});

	it("blocks a junction or symlink that escapes the workspace", () => {
		const link = join(workspace, "link");
		try {
			symlinkSync(outside, link, process.platform === "win32" ? "junction" : "dir");
		} catch (error) {
			if ((error as NodeJS.ErrnoException).code === "EPERM") return;
			throw error;
		}
		const pathGuard = guard(workspace, agentDir);
		expect(pathGuard.check("link/secret.txt", false).allowed).toBe(false);
		expect(pathGuard.check("link/new.txt", true).allowed).toBe(false);
		expect(pathGuard.isEscapingWorkspace("link/secret.txt")).toBe(true);
		expect(
			evaluatePermission(
				{ toolName: "bash", input: { command: "cat link/secret.txt" }, cwd: workspace },
				config({ mode: "yolo" }),
				pathGuard,
				new Set(),
			).decision,
		).toBe("deny");
	});

	it("allows read-only package documentation but not writes", () => {
		const pathGuard = guard(workspace, agentDir);
		expect(pathGuard.check(getReadmePath(), false).allowed).toBe(true);
		expect(pathGuard.check(getReadmePath(), true).allowed).toBe(false);
	});
});

describe("siwah permission config", () => {
	it("parses modes, rules, and additive deny paths", () => {
		const parsed = parsePermissionsConfig({
			mode: "auto-edit",
			rules: [{ tool: "write", path: "src/**", decision: "allow" }],
			denyPaths: ["private/**"],
		});
		expect(parsed.mode).toBe("auto-edit");
		expect(parsed.rules).toEqual([{ tool: "write", path: "src/**", decision: "allow" }]);
		expect(parsed.denyPaths).toContain("private/**");
		expect(parsed.denyPaths).toContain(".env");
	});

	it("rejects invalid modes, decisions, and rule shapes", () => {
		expect(() => parsePermissionsConfig({ mode: "sometimes" })).toThrow();
		expect(() => parsePermissionsConfig({ rules: [{ tool: "bash", decision: "maybe" }] })).toThrow();
		expect(() => parsePermissionsConfig({ rules: [{ decision: "allow" }] })).toThrow();
	});
});

describe("siwah permission policy", () => {
	let workspace: string;
	let agentDir: string;
	let pathGuard: PathGuard;

	beforeEach(() => {
		workspace = tempDir();
		agentDir = join(workspace, "agent");
		mkdirSync(agentDir, { recursive: true });
		pathGuard = guard(workspace, agentDir);
	});

	it("applies ask, auto-edit, and yolo defaults", () => {
		const evaluate = (mode: PermissionsConfig["mode"], toolName: string, input: Record<string, unknown>) =>
			evaluatePermission({ toolName, input, cwd: workspace }, config({ mode }), pathGuard, new Set()).decision;
		expect(evaluate("ask", "read", { path: "README.md" })).toBe("allow");
		expect(evaluate("ask", "write", { path: "README.md" })).toBe("ask");
		expect(evaluate("auto-edit", "write", { path: "README.md" })).toBe("allow");
		expect(evaluate("ask", "bash", { command: "git status" })).toBe("ask");
		expect(evaluate("ask", "todo", {})).toBe("allow");
		expect(evaluate("ask", "ask_user", {})).toBe("allow");
		expect(evaluate("ask", "tool_search", {})).toBe("allow");
		expect(evaluate("yolo", "bash", { command: "git status" })).toBe("allow");
		for (const toolName of ["unknown_tool", "some_extension_tool", "mcp__docs__read", "subagent"]) {
			expect(evaluate("ask", toolName, { value: 1 }), toolName).toBe("ask");
			expect(evaluate("yolo", toolName, { value: 1 }), toolName).toBe("allow");
		}
	});

	it("uses last matching rule over earlier rules and mode", () => {
		const rules = [
			{ tool: "bash", command: "git *", decision: "allow" as const },
			{ tool: "bash", command: "git push *", decision: "deny" as const },
		];
		const evaluate = (command: string) =>
			evaluatePermission(
				{ toolName: "bash", input: { command }, cwd: workspace },
				config({ rules }),
				pathGuard,
				new Set(),
			).decision;
		expect(evaluate("git status")).toBe("allow");
		expect(evaluate("git push origin main")).toBe("deny");
	});

	it("denies catastrophic commands in every mode", () => {
		for (const mode of ["ask", "auto-edit", "yolo"] as const) {
			expect(
				evaluatePermission(
					{ toolName: "bash", input: { command: "rm -rf /" }, cwd: workspace },
					config({ mode }),
					pathGuard,
					new Set(),
				).decision,
			).toBe("deny");
			expect(
				evaluatePermission(
					{ toolName: "bash", input: { command: "rm -rf build" }, cwd: workspace },
					config({ mode }),
					pathGuard,
					new Set(),
				).decision,
			).toBe(mode === "yolo" ? "allow" : "ask");
		}
	});

	it("denies literal secret operands even in yolo", () => {
		for (const [toolName, command] of [
			["bash", "cat .env"],
			["bash", "Get-Content './.ENV.local'"],
			["bash", "cat ./agent/auth.json"],
			["bash", "git show HEAD:.env"],
			["powershell", "Get-Content .env"],
		] as const) {
			expect(
				evaluatePermission(
					{ toolName, input: { command }, cwd: workspace },
					config({ mode: "yolo" }),
					pathGuard,
					new Set(),
				).decision,
				command,
			).toBe("deny");
		}
		expect(isCatastrophicCommand("rm -rf build")).toBe(false);
		expect(isCatastrophicCommand("rm -rf C:\\")).toBe(true);
		expect(isCatastrophicCommand("shutdown /s")).toBe(true);
		expect(isCatastrophicCommand("bash -c 'rm -rf /'")).toBe(true);
		expect(isCatastrophicCommand("powershell -Command 'Remove-Item -Recurse C:'")).toBe(true);
		expect(isCatastrophicCommand("cmd /c rd /s /q C:\\")).toBe(true);
		expect(isCatastrophicCommand("rm -rf $HOME")).toBe(true);
		expect(isCatastrophicCommand(`rm -rf \${HOME}/`)).toBe(true);
	});

	it("blocks secret paths through read, edit, grep, find, ls, and extension tools", () => {
		for (const [toolName, input] of [
			["read", { path: ".env" }],
			["edit", { path: ".env", edits: [] }],
			["grep", { pattern: "TOKEN", path: ".env" }],
			["find", { pattern: "*.env" }],
			["ls", { path: ".env" }],
			["some_extension_tool", { path: ".env" }],
		] as const) {
			expect(
				evaluatePermission({ toolName, input, cwd: workspace }, config({ mode: "yolo" }), pathGuard, new Set())
					.decision,
				toolName,
			).toBe("deny");
		}
	});

	it("enforces read-only plan mode before rules and approvals", () => {
		const readOnly = { allowedTools: new Set(["todo", "ask_user"]) };
		const evaluate = (toolName: string, input: Record<string, unknown>) =>
			evaluatePermission(
				{ toolName, input, cwd: workspace },
				config({ mode: "yolo" }),
				pathGuard,
				new Set(),
				readOnly,
			).decision;
		expect(evaluate("read", { path: "README.md" })).toBe("allow");
		expect(evaluate("write", { path: "README.md" })).toBe("deny");
		expect(evaluate("bash", { command: "git status" })).toBe("allow");
		expect(evaluate("bash", { command: "rm -rf build" })).toBe("deny");
		expect(evaluate("bash", { command: "cat .env" })).toBe("deny");
		expect(evaluate("todo", {})).toBe("allow");
		expect(evaluate("ask_user", {})).toBe("allow");
		expect(evaluate("unknown_tool", {})).toBe("deny");
	});

	it("matches path rules with globs", () => {
		const rules = [{ tool: "write", path: "src/**", decision: "allow" as const }];
		expect(
			evaluatePermission(
				{ toolName: "write", input: { path: "src/main.ts" }, cwd: workspace },
				config({ rules }),
				pathGuard,
				new Set(),
			).decision,
		).toBe("allow");
		expect(
			evaluatePermission(
				{ toolName: "write", input: { path: "README.md" }, cwd: workspace },
				config({ rules }),
				pathGuard,
				new Set(),
			).decision,
		).toBe("ask");
	});
});

describe("siwah permission controller", () => {
	let workspace: string;
	let agentDir: string;

	beforeEach(() => {
		workspace = tempDir();
		agentDir = join(workspace, "agent");
		mkdirSync(agentDir, { recursive: true });
	});

	afterEach(() => {
		unregisterSiwahPermissionController("test-session");
	});

	it("denies an ask decision without UI", async () => {
		const controller = registerSiwahPermissionController({
			sessionId: "test-session",
			cwd: workspace,
			agentDir,
			config: config({ mode: "ask" }),
		});
		await expect(
			controller.authorize({
				sessionId: "test-session",
				cwd: workspace,
				toolName: "bash",
				toolCallId: "call-1",
				input: { command: "git status" },
			}),
		).resolves.toMatchObject({ allow: false, decision: "ask" });
	});

	it("remembers session and always approvals", async () => {
		const answers = ["Allow for session", "Allow once", "Always allow"];
		const controller = registerSiwahPermissionController({
			sessionId: "test-session",
			cwd: workspace,
			agentDir,
			config: config({ mode: "ask" }),
			ui: { hasUI: true, select: async () => answers.shift() },
		});
		const request = {
			sessionId: "test-session",
			cwd: workspace,
			toolName: "bash",
			toolCallId: "call-1",
			input: { command: "git status" },
		};
		expect((await controller.authorize(request)).allow).toBe(true);
		expect((await controller.authorize({ ...request, toolCallId: "call-2" })).allow).toBe(true);
		expect((await controller.authorize({ ...request, toolCallId: "call-3", input: { command: "pwd" } })).allow).toBe(
			true,
		);
		expect((await controller.authorize({ ...request, toolCallId: "call-4", input: { command: "ls" } })).allow).toBe(
			true,
		);
		// "Always allow" covers the tool without another prompt.
		expect(
			(await controller.authorize({ ...request, toolCallId: "call-5", input: { command: "echo hi" } })).allow,
		).toBe(true);
	});

	it("auto-edit allows writes without UI but still asks for bash", async () => {
		const controller = registerSiwahPermissionController({
			sessionId: "test-session",
			cwd: workspace,
			agentDir,
			config: config({ mode: "auto-edit" }),
		});
		await expect(
			controller.authorize({
				sessionId: "test-session",
				cwd: workspace,
				toolName: "write",
				toolCallId: "call-1",
				input: { path: "README.md", content: "x" },
			}),
		).resolves.toMatchObject({ allow: true });
		await expect(
			controller.authorize({
				sessionId: "test-session",
				cwd: workspace,
				toolName: "bash",
				toolCallId: "call-2",
				input: { command: "git status" },
			}),
		).resolves.toMatchObject({ allow: false, decision: "ask" });
	});

	it("fails closed when the prompt throws", async () => {
		const controller = registerSiwahPermissionController({
			sessionId: "test-session",
			cwd: workspace,
			agentDir,
			config: config({ mode: "ask" }),
			ui: {
				hasUI: true,
				select: async () => {
					throw new Error("dialog failed");
				},
			},
		});
		await expect(
			controller.authorize({
				sessionId: "test-session",
				cwd: workspace,
				toolName: "write",
				toolCallId: "call-1",
				input: { path: "x.txt" },
			}),
		).resolves.toMatchObject({ allow: false, reason: expect.stringContaining("dialog failed") });
	});

	it("applies the core read-only policy to final tool arguments", async () => {
		const previousMode = process.env.SIWAH_PERMISSION_MODE;
		const previousAgentDir = process.env.SIWAH_CODING_AGENT_DIR;
		process.env.SIWAH_PERMISSION_MODE = "yolo";
		process.env.SIWAH_CODING_AGENT_DIR = agentDir;
		setSiwahReadOnly("readonly-session", { allowedTools: new Set(["todo", "ask_user"]) });
		try {
			const request = (toolName: string, input: Record<string, unknown>) => ({
				sessionId: "readonly-session",
				cwd: workspace,
				toolName,
				toolCallId: "call-1",
				input,
			});
			await expect(authorizeSiwahToolCall(request("write", { path: "x.txt", content: "x" }))).resolves.toMatchObject(
				{
					allow: false,
					decision: "deny",
				},
			);
			await expect(authorizeSiwahToolCall(request("bash", { command: "git status" }))).resolves.toMatchObject({
				allow: true,
			});
			await expect(authorizeSiwahToolCall(request("bash", { command: "git checkout main" }))).resolves.toMatchObject(
				{
					allow: false,
				},
			);
			await expect(authorizeSiwahToolCall(request("todo", {}))).resolves.toMatchObject({ allow: true });
			await expect(authorizeSiwahToolCall(request("unknown_tool", {}))).resolves.toMatchObject({ allow: false });
		} finally {
			setSiwahReadOnly("readonly-session");
			unregisterSiwahPermissionController("readonly-session");
			if (previousMode === undefined) delete process.env.SIWAH_PERMISSION_MODE;
			else process.env.SIWAH_PERMISSION_MODE = previousMode;
			if (previousAgentDir === undefined) delete process.env.SIWAH_CODING_AGENT_DIR;
			else process.env.SIWAH_CODING_AGENT_DIR = previousAgentDir;
		}
	});

	it("denies unknown tools without UI", async () => {
		const previousMode = process.env.SIWAH_PERMISSION_MODE;
		const previousAgentDir = process.env.SIWAH_CODING_AGENT_DIR;
		process.env.SIWAH_PERMISSION_MODE = "ask";
		process.env.SIWAH_CODING_AGENT_DIR = agentDir;
		await expect(
			authorizeSiwahToolCall({
				sessionId: "default-session",
				cwd: workspace,
				toolName: "some_extension_tool",
				toolCallId: "call-1",
				input: {},
			}),
		).resolves.toMatchObject({ allow: false });
		unregisterSiwahPermissionController("default-session");
		if (previousMode === undefined) delete process.env.SIWAH_PERMISSION_MODE;
		else process.env.SIWAH_PERMISSION_MODE = previousMode;
		if (previousAgentDir === undefined) delete process.env.SIWAH_CODING_AGENT_DIR;
		else process.env.SIWAH_CODING_AGENT_DIR = previousAgentDir;
	});
});

describe("siwah read-only command guard", () => {
	it("allows inspection commands and rejects mutators or hidden execution", () => {
		for (const command of [
			"ls",
			"git status",
			"git diff --stat",
			"cat README.md",
			"grep -R foo src",
			"find . -name '*.ts'",
			"cat README.md | grep foo",
		]) {
			expect(isReadOnlyCommand(command), command).toBe(true);
		}
		for (const command of [
			"rm -rf build",
			"git checkout main",
			"git branch -D old",
			"git diff --output=patch.diff",
			"echo hi > file",
			"cat $(rm -rf /)",
			"find . -delete",
			"rg --pre cat needle",
			"npm test",
			"python -c 'print(1)'",
		]) {
			expect(isReadOnlyCommand(command), command).toBe(false);
		}
	});
});

describe("siwah credential redaction", () => {
	it("redacts credentials and private keys without changing structure", () => {
		const text = [
			"password=synthetic-password-12345",
			`github_pat_${"x".repeat(30)}`,
			`oc_sk_${"a".repeat(32)}`,
			"-----BEGIN OPENSSH PRIVATE KEY-----",
			"synthetic-key-body",
			"-----END OPENSSH PRIVATE KEY-----",
			"Bearer abcdefghijklmnopqrstuvwxyz",
		].join("\n");
		const redacted = redactSecrets(text);
		expect(redacted).not.toContain("synthetic-password-12345");
		expect(redacted).not.toContain("x".repeat(30));
		expect(redacted).not.toContain("synthetic-key-body");
		expect(redacted).toContain("[REDACTED]");
	});

	it("redacts tool content, details, and structured content", () => {
		const secret = `ghp_${"a".repeat(36)}`;
		const result = redactToolResult({
			content: [{ type: "text", text: `token=${secret}` }],
			details: { nested: { password: secret } },
			structuredContent: { api_key: secret },
		});
		expect(result.changed).toBe(true);
		expect(result.content[0]).toMatchObject({ type: "text", text: "token=[REDACTED]" });
		expect(JSON.stringify(result.details)).not.toContain(secret);
		expect(JSON.stringify(result.structuredContent)).not.toContain(secret);
	});

	it("uses an object key as part of a credential pattern", () => {
		const synthetic = "synthetic-password-12345";
		const result = redactToolResult({
			content: [],
			details: { token: synthetic },
			structuredContent: { password: synthetic },
		});
		expect(JSON.stringify(result.details)).not.toContain(synthetic);
		expect(JSON.stringify(result.structuredContent)).not.toContain(synthetic);
	});
});
