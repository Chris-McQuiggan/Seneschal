// A response pack as the Responses page edits it (design 6.2): JSON mapping each outcome key, or
// `_default`, to groups of lines. A group has `say` (a line or a list of lines), an optional
// `when` condition and an optional `weight`. The core checks every pack it is sent; this only
// turns the text into something to edit and back.

export const DEFAULT_KEY = "_default";

export interface Group {
	say: string[];
	when: string;
	weight: number;
}

export type Pack = Map<string, Group[]>;

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toGroup(value: unknown): Group | null {
	if (!isRecord(value)) return null;
	const known = new Set(["say", "when", "weight"]);
	if (Object.keys(value).some((k) => !known.has(k))) return null;
	const { say, when, weight } = value;
	let lines: string[];
	if (typeof say === "string") lines = [say];
	else if (Array.isArray(say) && say.every((s) => typeof s === "string")) {
		lines = say;
	} else return null;
	if (when !== undefined && when !== null && typeof when !== "string") {
		return null;
	}
	if (weight !== undefined && typeof weight !== "number") return null;
	return { say: lines, when: when ?? "", weight: weight ?? 1 };
}

/** The pack in `text`, or null when it is not JSON this page can edit as lines. */
export function parsePack(text: string): Pack | null {
	let data: unknown;
	try {
		data = JSON.parse(text);
	} catch {
		return null;
	}
	if (!isRecord(data)) return null;
	const pack: Pack = new Map();
	for (const [key, value] of Object.entries(data)) {
		if (!Array.isArray(value)) return null;
		const groups = value.map(toGroup);
		if (groups.some((g) => g === null)) return null;
		pack.set(key, groups as Group[]);
	}
	return pack;
}

/** The pack as the file stores it: tab-indented, a lone line as a string, defaults left out. */
export function packText(pack: Pack): string {
	const out: Record<string, Record<string, unknown>[]> = {};
	for (const [key, groups] of pack) {
		out[key] = groups.map((g) => {
			const group: Record<string, unknown> = {};
			if (g.when.trim()) group.when = g.when.trim();
			group.say = g.say.length === 1 ? g.say[0] : [...g.say];
			if (g.weight !== 1) group.weight = g.weight;
			return group;
		});
	}
	return `${JSON.stringify(out, null, "\t")}\n`;
}

/** Whether two texts are the same pack, however each is laid out. */
export function samePack(a: string, b: string): boolean {
	if (a === b) return true;
	const [one, other] = [parsePack(a), parsePack(b)];
	return one !== null && other !== null && packText(one) === packText(other);
}

/** The key whose lines an outcome uses from a pack: itself, its nearest parent of two words or
 * more, then `_default`, unless Seneschal has a plain line for it (`plain`); null when it uses none
 * of them. As the responder falls back. */
export function fallbackOf(
	key: string,
	keys: Iterable<string>,
	plain = false,
): string | null {
	const have = new Set(keys);
	const parts = key.split(".");
	for (let i = parts.length; i > 1; i--) {
		const candidate = parts.slice(0, i).join(".");
		if (have.has(candidate)) return candidate;
	}
	return have.has(DEFAULT_KEY) && !plain ? DEFAULT_KEY : null;
}

/** How many lines a key's groups hold. */
export function lineCount(groups: Group[] | undefined): number {
	return (groups ?? []).reduce((n, g) => n + g.say.length, 0);
}
