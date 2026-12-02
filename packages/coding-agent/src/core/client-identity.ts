import type { ClientAttribution, ClientIdentity } from "@zidanmubarak/siwah-ai";
import { APP_NAME, SIWAH_VERSION } from "../config.ts";

/** siwah's attribution and User-Agent identity for provider requests. */
export const SIWAH_ATTRIBUTION: ClientAttribution = {
	name: APP_NAME,
	url: "https://github.com/zidanmubarak/siwah",
	categories: ["cli-agent"],
};

/**
 * How siwah's requests identify it to providers: a detailed `User-Agent` with siwah's version, and
 * attribution to siwah as a CLI agent. The user-visible version is separate from the Pi base version
 * so extension package compatibility checks keep using Pi's version.
 */
export function getClientIdentity(): ClientIdentity {
	return {
		userAgent: "detailed",
		version: SIWAH_VERSION,
		attribution: SIWAH_ATTRIBUTION,
	};
}
