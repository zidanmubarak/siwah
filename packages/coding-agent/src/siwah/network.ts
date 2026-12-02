/*
 * siwah-specific network policy. Every Pi-hosted service or automatic download
 * is off unless the user sets the matching environment variable.
 */

const DEFAULT_CATALOG_BASE_URL = "https://pi.dev";

/** Pi release checks are opt-in. */
export function isPiVersionCheckEnabled(): boolean {
	return process.env.SIWAH_ALLOW_PI_VERSION_CHECK === "1";
}

/** Remote model catalogs are opt-in. */
export function isRemoteCatalogEnabled(): boolean {
	const value = process.env.SIWAH_REMOTE_MODEL_CATALOG;
	return value === "1" || value?.toLowerCase() === "true";
}

/** Base URL for the opt-in remote catalog. */
export function getRemoteCatalogBaseUrl(): string {
	return process.env.SIWAH_MODEL_CATALOG_URL || DEFAULT_CATALOG_BASE_URL;
}

/** siwah does not download tools from GitHub unless the user opts in. */
export function isToolDownloadEnabled(): boolean {
	const value = process.env.SIWAH_ALLOW_TOOL_DOWNLOAD;
	return value === "1" || value?.toLowerCase() === "true";
}

/** Configured-package update checks are opt-in. */
export function isExtensionUpdateCheckEnabled(): boolean {
	return process.env.SIWAH_CHECK_EXTENSION_UPDATES === "1";
}
