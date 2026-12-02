/** Mandatory siwah permission extension: mode flags, /permissions, and footer status. */

import { getAgentDir } from "../../config.ts";
import type { ExtensionAPI, ExtensionContext, ExtensionFactory } from "../../core/extensions/types.ts";
import { DEFAULT_PERMISSIONS, loadPermissionsConfig, normalizeMode } from "./config.ts";
import {
	getSiwahPermissionController,
	registerSiwahPermissionController,
	unregisterSiwahPermissionController,
} from "./controller.ts";
import type { PermissionsConfig, SiwahPermissionUi } from "./types.ts";

const STATUS_KEY = "siwah-permissions";

function applyStatus(ctx: ExtensionContext, mode: PermissionsConfig["mode"]): void {
	ctx.ui.setStatus(STATUS_KEY, mode);
}

function loadConfig(ctx: ExtensionContext, pi: ExtensionAPI): PermissionsConfig {
	let config: PermissionsConfig;
	try {
		config = loadPermissionsConfig(getAgentDir());
	} catch (error) {
		const message = error instanceof Error ? error.message : String(error);
		ctx.ui.notify(`siwah permissions: ${message}. Using built-in defaults.`, "warning");
		config = DEFAULT_PERMISSIONS;
	}
	const flag = pi.getFlag("permission");
	const flagMode = typeof flag === "string" ? normalizeMode(flag) : undefined;
	if (typeof flag === "string" && !flagMode) {
		ctx.ui.notify(`siwah permissions: unknown --permission value "${flag}".`, "warning");
	}
	const allowAll = pi.getFlag("allow-all") === true || pi.getFlag("bypass") === true;
	const envMode = normalizeMode(process.env.SIWAH_PERMISSION_MODE);
	return {
		...config,
		mode: allowAll ? "yolo" : (flagMode ?? envMode ?? config.mode),
	};
}

function uiFor(ctx: ExtensionContext): SiwahPermissionUi {
	return {
		hasUI: ctx.hasUI,
		...(ctx.signal ? { signal: ctx.signal } : {}),
		select: (title, options, opts) => ctx.ui.select(title, options, opts),
		notify: (message, type) => ctx.ui.notify(message, type),
	};
}

export const siwahPermissionsExtension: ExtensionFactory = (pi: ExtensionAPI) => {
	pi.registerFlag("allow-all", {
		description: "Start with siwah yolo permissions (catastrophic and secret-path checks still apply)",
		type: "boolean",
		default: false,
	});
	pi.registerFlag("bypass", {
		description: "Alias for --allow-all",
		type: "boolean",
		default: false,
	});
	pi.registerFlag("permission", {
		description: "Startup permission mode: ask, auto-edit, or yolo",
		type: "string",
	});

	pi.registerCommand("permissions", {
		description: "Show or change the siwah permission mode",
		getArgumentCompletions: (prefix) =>
			["ask", "auto-edit", "yolo"]
				.filter((value) => value.startsWith(prefix))
				.map((value) => ({ value, label: value })),
		handler: async (args, ctx) => {
			const sessionId = ctx.sessionManager.getSessionId();
			const controller =
				getSiwahPermissionController(sessionId) ??
				registerSiwahPermissionController({
					sessionId,
					cwd: ctx.cwd,
					config: loadConfig(ctx, pi),
					ui: uiFor(ctx),
				});
			const requested = args.trim().toLowerCase();
			if (!requested) {
				controller.cycleMode();
			} else {
				const mode = normalizeMode(requested);
				if (!mode) {
					ctx.ui.notify(`Unknown permission mode "${requested}". Use ask, auto-edit, or yolo.`, "warning");
					return;
				}
				controller.setMode(mode);
			}
			applyStatus(ctx, controller.mode);
			ctx.ui.notify(`Permission mode: ${controller.mode}`, "info");
		},
	});

	pi.on("session_start", async (_event, ctx) => {
		const sessionId = ctx.sessionManager.getSessionId();
		const controller = registerSiwahPermissionController({
			sessionId,
			cwd: ctx.cwd,
			config: loadConfig(ctx, pi),
			ui: uiFor(ctx),
		});
		applyStatus(ctx, controller.mode);
	});

	pi.on("session_shutdown", async (_event, ctx) => {
		unregisterSiwahPermissionController(ctx.sessionManager.getSessionId());
		ctx.ui.setStatus(STATUS_KEY, undefined);
	});
};

export default siwahPermissionsExtension;
