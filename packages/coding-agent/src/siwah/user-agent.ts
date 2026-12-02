import { formatUserAgent } from "@zidanmubarak/siwah-ai";
import { SIWAH_VERSION } from "../config.ts";
import { SIWAH_ATTRIBUTION } from "../core/client-identity.ts";

/** siwah's detailed `User-Agent` for its own network requests. */
export function getSiwahUserAgent(version: string = SIWAH_VERSION): string {
	return formatUserAgent({ userAgent: "detailed", version, attribution: SIWAH_ATTRIBUTION });
}
