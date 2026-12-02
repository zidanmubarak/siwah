import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import {
	detectCommands,
	newFailures,
	parseVerifyToml,
	Verifier,
	type VerifyCommand,
	type VerifyReport,
} from "../src/siwah/recovery/verify.ts";

const tempDirs: string[] = [];

function tempDir(prefix: string): string {
	const dir = mkdtempSync(join(tmpdir(), prefix));
	tempDirs.push(dir);
	return dir;
}

function allowAll(_command: VerifyCommand): Promise<{ allow: boolean }> {
	return Promise.resolve({ allow: true });
}

function report(commands: VerifyReport["commands"]): VerifyReport {
	return {
		status: commands.some((command) => !command.ok && !command.flaky) ? "failed" : "passed",
		commands,
		summary: "test report",
	};
}

function result(name: string, ok: boolean, output: string, exitCode = ok ? 0 : 1): VerifyReport["commands"][number] {
	return {
		name,
		command: `${name}-command`,
		ok,
		exitCode,
		durationMs: 1,
		timedOut: false,
		flaky: false,
		output,
		denied: false,
		executionError: false,
		failureFingerprint: output,
	};
}

afterEach(() => {
	for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe("verify.toml parsing", () => {
	it("reads the commands table from double and single quoted values", () => {
		expect(
			parseVerifyToml(
				[
					"# project checks",
					"[commands]",
					'test = "npm test"',
					"lint = 'npm run lint' # comment",
					"[other]",
					'ignored = "true"',
				].join("\n"),
			),
		).toEqual([
			{ name: "test", command: "npm test" },
			{ name: "lint", command: "npm run lint" },
		]);
	});
});

describe("verifier detection", () => {
	it("detects package scripts with the lockfile's runner", () => {
		const workspace = tempDir("siwah-verify-detect-");
		writeFileSync(
			join(workspace, "package.json"),
			JSON.stringify({ scripts: { test: "vitest run", lint: "eslint .", typecheck: "tsc --noEmit" } }),
		);
		writeFileSync(join(workspace, "pnpm-lock.yaml"), "");
		expect(detectCommands(workspace)).toEqual([
			{ name: "test", command: "pnpm run test" },
			{ name: "lint", command: "pnpm run lint" },
			{ name: "typecheck", command: "pnpm run typecheck" },
		]);
	});

	it("returns unavailable for an empty workspace", async () => {
		const workspace = tempDir("siwah-verify-empty-");
		const verifier = new Verifier({ workspace, sessionId: "ses_verify", authorize: allowAll });
		await expect(verifier.run()).resolves.toMatchObject({ status: "unavailable", commands: [] });
	});
});

describe("verifier execution", () => {
	it("marks a test that fails once and passes on retry as flaky", async () => {
		const workspace = tempDir("siwah-verify-flaky-");
		writeFileSync(
			join(workspace, "check.js"),
			[
				"const fs = require('node:fs');",
				"const file = 'count.txt';",
				"const value = fs.existsSync(file) ? Number(fs.readFileSync(file, 'utf-8')) : 0;",
				"fs.writeFileSync(file, String(value + 1));",
				"process.exit(value >= 1 ? 0 : 1);",
			].join("\n"),
		);
		writeFileSync(join(workspace, "verify.toml"), '[commands]\ntest = "node check.js"\n');
		const verifier = new Verifier({ workspace, sessionId: "ses_verify", authorize: allowAll });
		const report = await verifier.run();
		expect(report.status).toBe("flaky");
		expect(report.commands[0]?.flaky).toBe(true);
	});

	it("reports a denied command as unrun and incomplete", async () => {
		const workspace = tempDir("siwah-verify-denied-");
		writeFileSync(join(workspace, "verify.toml"), '[commands]\ntest = "node -e \\"process.exit(0)\\""\n');
		const verifier = new Verifier({
			workspace,
			sessionId: "ses_verify",
			authorize: async () => ({ allow: false, reason: "denied by test" }),
		});
		const report = await verifier.run();
		expect(report.status).toBe("failed");
		expect(report.commands[0]).toMatchObject({ denied: true, output: "denied by test" });
		expect(newFailures(report, null)).toHaveLength(1);
	});

	it("distinguishes new failures from baseline failures", () => {
		const baseline = report([result("test", false, "same failure")]);
		expect(newFailures(report([result("test", false, "same failure")]), baseline)).toEqual([]);
		expect(newFailures(report([result("test", false, "different failure")]), baseline)).toHaveLength(1);
		expect(newFailures(report([result("test", true, "")]), baseline)).toEqual([]);
		expect(newFailures(report([result("test", false, "x")]), null)).toHaveLength(1);
	});

	it("stops a running verifier when the run signal aborts", async () => {
		const workspace = tempDir("siwah-verify-abort-");
		writeFileSync(join(workspace, "verify.toml"), '[commands]\ntest = "node -e \\"setTimeout(() => {}, 10000)\\""\n');
		const verifier = new Verifier({ workspace, sessionId: "ses_verify", authorize: allowAll, timeoutMs: 30_000 });
		const controller = new AbortController();
		const run = verifier.run(controller.signal);
		setTimeout(() => controller.abort(), 100);
		const report = await run;
		expect(report.status).toBe("unavailable");
		expect(report.summary).toContain("aborted");
	});

	it("uses verify.toml commands over auto-detection", async () => {
		const workspace = tempDir("siwah-verify-toml-");
		mkdirSync(join(workspace, "tests"));
		writeFileSync(
			join(workspace, "verify.toml"),
			`[commands]\ntest = "\\"${process.execPath.replace(/\\/gu, "/")}\\" -e \\"console.log('ok')\\""\n`,
		);
		const verifier = new Verifier({ workspace, sessionId: "ses_verify", authorize: allowAll });
		expect(verifier.commandList()).toEqual([
			{ name: "test", command: `"${process.execPath.replace(/\\/gu, "/")}" -e "console.log('ok')"` },
		]);
		const run = await verifier.run();
		expect(run.status, run.summary).toBe("passed");
	});
});
