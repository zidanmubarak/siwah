import { Container, getKeybindings, Spacer, Text } from "@zidanmubarak/siwah-tui";
import { APP_NAME, getAgentDir } from "../../../config.ts";
import { siwahLogoLines, siwahWordmark, supportsSiwahLogo } from "../../../siwah/logo.ts";
import { theme } from "../theme/theme.ts";
import { DynamicBorder } from "./dynamic-border.ts";
import { keyHint } from "./keybinding-hints.ts";

export interface FirstTimeSetupResult {
	/** Kept for compatibility with the settings writer. siwah never enables analytics. */
	shareAnalytics: boolean;
}

export interface FirstTimeSetupOptions {
	onSubmit: (result: FirstTimeSetupResult) => void;
	onCancel: () => void;
}

/** The question the dialog asks. */
export const FIRST_TIME_SETUP_QUESTION = "Welcome to siwah. Press Enter to continue.";

/** First-time welcome. siwah has no analytics opt-in. */
export class FirstTimeSetupComponent extends Container {
	private readonly options: FirstTimeSetupOptions;

	constructor(options: FirstTimeSetupOptions) {
		super();
		this.options = options;
		this.update();
	}

	/** Rebuild on theme changes, e.g. when the system theme receives the terminal's colors. */
	override invalidate(): void {
		this.update();
		super.invalidate();
	}

	private update(): void {
		this.clear();
		this.addChild(new DynamicBorder());
		this.addChild(new Spacer(1));
		const logo = supportsSiwahLogo() ? siwahLogoLines().join("\n") : siwahWordmark();
		this.addChild(new Text(logo, 1, 0));
		this.addChild(new Spacer(1));
		this.addChild(new Text(theme.fg("accent", theme.bold(`Welcome to ${APP_NAME}.`)), 1, 0));
		this.addChild(new Spacer(1));
		this.addChild(
			new Text(
				theme.fg(
					"muted",
					`${APP_NAME} is a coding agent harness based on Pi 1.7.0. It does not send usage data.\nConfiguration lives in ${getAgentDir()}. Press Enter to continue.`,
				),
				1,
				0,
			),
		);
		this.addChild(new Spacer(1));
		this.addChild(new Text(keyHint("tui.select.confirm", "continue"), 1, 0));
		this.addChild(new Spacer(1));
		this.addChild(new DynamicBorder());
	}

	handleInput(keyData: string): void {
		const kb = getKeybindings();
		if (kb.matches(keyData, "tui.select.confirm") || keyData === "\n" || keyData === "\r") {
			this.options.onSubmit({ shareAnalytics: false });
		} else if (kb.matches(keyData, "tui.select.cancel")) {
			this.options.onCancel();
		}
	}
}
