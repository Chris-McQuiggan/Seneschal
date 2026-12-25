/**
 * What Seneschal's own tools may control, as the core reads it (ADR-012 point 5): entity IDs in
 * which `*` stands for any text, allowed unless `!` is in front. A pattern that denies wins.
 */

/** The JSON Schema format of a list of these patterns. */
export const CONTROL_PATTERNS = "control-patterns";

function covers(pattern: string, domain: string): boolean {
	const parts = (pattern.split(".")[0] ?? "").split("*");
	const text = parts.map((p) => p.replace(/[^a-z0-9_]/g, "\\$&")).join(".*");
	return new RegExp(`^${text}$`).test(domain);
}

/** The domains the default list denies that these patterns allow, in whole or in part. */
export function guardedAllowed(
	defaults: string[],
	patterns: string[],
): string[] {
	const allowed = patterns.filter((p) => !p.startsWith("!"));
	const denied = patterns
		.filter((p) => p === "!*" || /^!.*\.\*+$/.test(p))
		.map((p) => p.slice(1));
	return defaults
		.filter((p) => p.startsWith("!"))
		.map((p) => p.slice(1).split(".")[0] ?? "")
		.filter(
			(domain) =>
				allowed.some((p) => covers(p, domain)) &&
				!denied.some((p) => covers(p, domain)),
		);
}
