/** Small glob matcher for permission rules and deny patterns. */

function escapeRegex(char: string): string {
	return /[\\^$.*+?()[\]{}|]/u.test(char) ? `\\${char}` : char;
}

export function globToRegExp(glob: string, caseInsensitive = false): RegExp {
	const normalized = glob.replace(/\\/gu, "/");
	let source = "";
	for (let index = 0; index < normalized.length; index++) {
		const char = normalized[index];
		if (char === "*") {
			if (normalized[index + 1] === "*") {
				source += ".*";
				index++;
				if (normalized[index + 1] === "/") index++;
			} else {
				source += "[^/]*";
			}
		} else if (char === "?") {
			source += "[^/]";
		} else {
			source += escapeRegex(char);
		}
	}
	return new RegExp(`^${source}$`, caseInsensitive ? "iu" : "u");
}

export function matchGlob(value: string, glob: string, caseInsensitive = false): boolean {
	const normalized = value.replace(/\\/gu, "/");
	const pattern = glob.replace(/\\/gu, "/");
	return globToRegExp(pattern, caseInsensitive).test(normalized);
}

export function matchesAnyGlob(value: string, globs: readonly string[], caseInsensitive = false): boolean {
	return globs.some((glob) => matchGlob(value, glob, caseInsensitive));
}
