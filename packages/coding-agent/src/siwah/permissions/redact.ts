/** Credential detection and redaction for tool results before they enter context or sessions. */

import type { ImageContent, JsonValue, TextContent } from "@zidanmubarak/siwah-ai";

const PRIVATE_KEY = /-----BEGIN (?:[A-Z0-9 ]*PRIVATE KEY)-----[\s\S]*?(?:-----END (?:[A-Z0-9 ]*PRIVATE KEY)-----|$)/giu;
const SECRET_PATTERNS: RegExp[] = [
	PRIVATE_KEY,
	/\bsk-[A-Za-z0-9_-]{20,}\b/gu,
	/\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}\b/gu,
	/\boc_sk_[A-Za-z0-9_-]{20,}\b/gu,
	/\bghs_[A-Za-z0-9_-]{20,}(?:\.[A-Za-z0-9_-]+){0,2}(?![A-Za-z0-9_-])/gu,
	/\bAKIA[0-9A-Z]{16}\b/gu,
	/\bAIza[0-9A-Za-z_-]{35}\b/gu,
	/\bxox[baprs]-[A-Za-z0-9-]{10,}\b/gu,
	/\b(?:api[_-]?key|secret|password|token|access_token|refresh_token|client_secret)['"]?\s*[:=]\s*['"]?[A-Za-z0-9_./+=-]{16,}/giu,
	/\bBearer\s+[A-Za-z0-9._~+/=-]{16,}/giu,
];

export const REDACTED = "[REDACTED]";

export function redactSecrets(value: string): string {
	let result = value;
	for (const pattern of SECRET_PATTERNS) result = result.replace(pattern, REDACTED);
	return result;
}

export function containsSecret(value: string): boolean {
	return SECRET_PATTERNS.some((pattern) => {
		pattern.lastIndex = 0;
		const found = pattern.test(value);
		pattern.lastIndex = 0;
		return found;
	});
}

interface Redacted<T> {
	value: T;
	changed: boolean;
}

function redactValue(value: unknown): Redacted<unknown> {
	if (typeof value === "string") {
		const redacted = redactSecrets(value);
		return { value: redacted, changed: redacted !== value };
	}
	if (Array.isArray(value)) {
		let changed = false;
		const result = value.map((entry) => {
			const redacted = redactValue(entry);
			changed ||= redacted.changed;
			return redacted.value;
		});
		return { value: changed ? result : value, changed };
	}
	if (typeof value === "object" && value !== null) {
		let changed = false;
		const result: Record<string, unknown> = {};
		for (const [key, entry] of Object.entries(value)) {
			// Follow 1.x: an object key can supply the "token" or "password" half of a
			// credential pattern even when the value alone carries no recognizable prefix.
			if (typeof entry === "string" && containsSecret(`${key}=${entry}`)) {
				const redacted = redactSecrets(entry);
				result[key] = redacted === entry ? REDACTED : redacted;
				changed = true;
				continue;
			}
			const redacted = redactValue(entry);
			result[key] = redacted.value;
			changed ||= redacted.changed;
		}
		return { value: changed ? result : value, changed };
	}
	return { value, changed: false };
}

export interface RedactedToolResult {
	content: (TextContent | ImageContent)[];
	details: unknown;
	structuredContent?: JsonValue;
	changed: boolean;
}

/** Redact text content and JSON details without changing image blocks or structure. */
export function redactToolResult(result: {
	content: (TextContent | ImageContent)[];
	details?: unknown;
	structuredContent?: unknown;
}): RedactedToolResult {
	let changed = false;
	const content = result.content.map((block) => {
		if (block.type !== "text") return block;
		const text = redactSecrets(block.text);
		if (text === block.text) return block;
		changed = true;
		return { ...block, text };
	});
	const details = redactValue(result.details);
	changed ||= details.changed;
	const structured = redactValue(result.structuredContent);
	changed ||= structured.changed;
	return {
		content,
		details: details.value,
		structuredContent: structured.value as JsonValue | undefined,
		changed,
	};
}

/** Redact a tool execution result in place. Returns whether anything changed. */
export function redactAgentToolResultInPlace(result: {
	content: (TextContent | ImageContent)[];
	details?: unknown;
	structuredContent?: JsonValue;
}): boolean {
	const redacted = redactToolResult(result);
	if (!redacted.changed) return false;
	result.content = redacted.content;
	result.details = redacted.details;
	if (redacted.structuredContent === undefined) delete result.structuredContent;
	else result.structuredContent = redacted.structuredContent;
	return true;
}

/** Redact a persisted tool-result message, including nested call previews, in place. */
export function redactToolResultMessageInPlace(message: {
	content: (TextContent | ImageContent)[];
	details?: unknown;
	structuredContent?: JsonValue;
	nestedCalls?: unknown;
}): boolean {
	let changed = redactAgentToolResultInPlace(message);
	if (message.nestedCalls !== undefined) {
		const nested = redactValue(message.nestedCalls);
		if (nested.changed) {
			message.nestedCalls = nested.value;
			changed = true;
		}
	}
	return changed;
}
