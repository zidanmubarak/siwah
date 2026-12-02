import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { formatUserAgent } from "@zidanmubarak/siwah-ai";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
	APP_COMMAND,
	APP_NAME,
	CONFIG_DIR_NAME,
	ENV_AGENT_DIR,
	getAgentDir,
	PI_BASE_VERSION,
	SIWAH_VERSION,
} from "../src/config.ts";
import { getClientIdentity, SIWAH_ATTRIBUTION } from "../src/core/client-identity.ts";
import { buildSystemPrompt } from "../src/core/system-prompt.ts";
import { refreshModelCatalogs } from "../src/modes/interactive/model-catalog-refresh.ts";
import { getAvailableThemes, getThemeByName, initTheme } from "../src/modes/interactive/theme/theme.ts";
import { handlePackageCommand } from "../src/package-manager-cli.ts";
import { siwahLogoLines, siwahWordmark, supportsUnicode } from "../src/siwah/logo.ts";
import { getRemoteCatalogBaseUrl, isPiVersionCheckEnabled, isRemoteCatalogEnabled } from "../src/siwah/network.ts";
import { checkForNewPiVersion } from "../src/utils/version-check.ts";

const originalAllowVersionCheck = process.env.SIWAH_ALLOW_PI_VERSION_CHECK;
const originalRemoteCatalog = process.env.SIWAH_REMOTE_MODEL_CATALOG;
const originalCatalogUrl = process.env.SIWAH_MODEL_CATALOG_URL;
const originalNoColor = process.env.NO_COLOR;
const originalAscii = process.env.SIWAH_ASCII;
const originalAgentDir = process.env[ENV_AGENT_DIR];

afterEach(() => {
	for (const [name, value] of [
		["SIWAH_ALLOW_PI_VERSION_CHECK", originalAllowVersionCheck],
		["SIWAH_REMOTE_MODEL_CATALOG", originalRemoteCatalog],
		["SIWAH_MODEL_CATALOG_URL", originalCatalogUrl],
		["NO_COLOR", originalNoColor],
		["SIWAH_ASCII", originalAscii],
	] as const) {
		if (value === undefined) delete process.env[name];
		else process.env[name] = value;
	}
	if (originalAgentDir === undefined) delete process.env[ENV_AGENT_DIR];
	else process.env[ENV_AGENT_DIR] = originalAgentDir;
	vi.unstubAllGlobals();
	process.exitCode = 0;
});

describe("siwah identity", () => {
	it("uses the siwah application, command, config directory, and versions", () => {
		expect(APP_NAME).toBe("siwah");
		expect(APP_COMMAND).toBe("siwah");
		expect(CONFIG_DIR_NAME).toBe(".siwah");
		expect(ENV_AGENT_DIR).toBe("SIWAH_CODING_AGENT_DIR");
		expect(SIWAH_VERSION).toBe("2.0.0-dev.0");
		expect(PI_BASE_VERSION).toBe("1.7.0");
		const agentDir = mkdtempSync(join(tmpdir(), "siwah-agent-dir-"));
		process.env[ENV_AGENT_DIR] = agentDir;
		expect(getAgentDir()).toBe(agentDir);
	});

	it("sends a siwah User-Agent and attribution to providers", () => {
		const identity = getClientIdentity();
		expect(identity.version).toBe(SIWAH_VERSION);
		expect(identity.attribution).toEqual(SIWAH_ATTRIBUTION);
		expect(SIWAH_ATTRIBUTION.name).toBe("siwah");
		expect(formatUserAgent(identity)).toMatch(/^siwah\/2\.0\.0-dev\.0 /);
	});

	it("uses a siwah system prompt and existing documentation paths", () => {
		const prompt = buildSystemPrompt({ cwd: process.cwd(), selectedTools: ["read"] });
		expect(prompt).toContain("running inside siwah");
		expect(prompt).not.toContain("running inside pi");
		expect(prompt).toContain("siwah documentation");
		for (const path of prompt.matchAll(/^(?:- (?:Base documentation|Additional docs|Examples): )(.+)$/gmu)) {
			expect(existsSync(path[1].split(" (")[0])).toBe(true);
		}
	});
});

describe("siwah network defaults", () => {
	it("does not check pi.dev for a newer version by default", async () => {
		delete process.env.SIWAH_ALLOW_PI_VERSION_CHECK;
		const fetchMock = vi.fn();
		vi.stubGlobal("fetch", fetchMock);
		expect(isPiVersionCheckEnabled()).toBe(false);
		await expect(checkForNewPiVersion("1.2.3")).resolves.toBeUndefined();
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it("keeps the remote catalog disabled unless opted in", async () => {
		delete process.env.SIWAH_REMOTE_MODEL_CATALOG;
		expect(isRemoteCatalogEnabled()).toBe(false);
		expect(getRemoteCatalogBaseUrl()).toBe("https://pi.dev");
		const refresh = vi.fn();
		const result = await refreshModelCatalogs({ refresh } as never, new AbortController().signal);
		expect(result).toEqual({ aborted: false, errors: new Map() });
		expect(refresh).not.toHaveBeenCalled();
		process.env.SIWAH_REMOTE_MODEL_CATALOG = "1";
		expect(isRemoteCatalogEnabled()).toBe(true);
		process.env.SIWAH_MODEL_CATALOG_URL = "http://127.0.0.1:9";
		expect(getRemoteCatalogBaseUrl()).toBe("http://127.0.0.1:9");
	});

	it("refuses core self-update instead of installing a Pi package", async () => {
		process.env[ENV_AGENT_DIR] = mkdtempSync(join(tmpdir(), "siwah-self-update-"));
		const error = vi.spyOn(console, "error").mockImplementation(() => {});
		process.exitCode = 0;
		const handled = await handlePackageCommand(["update"], {});
		expect(handled).toBe(true);
		expect(process.exitCode).toBe(1);
		expect(error.mock.calls.flat().join("\n")).toContain("self-update is disabled");
		error.mockRestore();
	});
});

describe("siwah theme and logo", () => {
	it("ships dark and light siwah themes", () => {
		expect(getAvailableThemes()).toEqual(expect.arrayContaining(["siwah-dark", "siwah-light"]));
		expect(getThemeByName("siwah-dark")?.name).toBe("siwah-dark");
		expect(getThemeByName("siwah-light")?.name).toBe("siwah-light");
	});

	it("honors NO_COLOR", () => {
		process.env.NO_COLOR = "1";
		const theme = getThemeByName("siwah-dark");
		expect(theme?.fg("accent", "plain")).toBe("plain");
		expect(theme?.getFgAnsi("accent")).toBe("");
		expect(theme?.bg("toolPendingBg", "plain")).toBe("plain");
	});

	it("renders the siwah wordmark when Unicode is unavailable", () => {
		process.env.SIWAH_ASCII = "1";
		expect(supportsUnicode()).toBe(false);
		initTheme("siwah-dark");
		expect(siwahWordmark()).toContain("siwah");
		expect(siwahLogoLines(true)).toHaveLength(3);
	});
});
