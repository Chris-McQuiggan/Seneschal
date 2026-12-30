// The weather as the Responses page's preview edits it: "2027-01-07 evening: cloudy, 4 to 11, with
// light rain and fog in Leeds", without a day for now, and with ";" between one time and the next.
import type { Fact } from "./facts";

export type Weather = Extract<Fact, { type?: "weather" }>;
type Item = Weather["items"][number];
type Sky = NonNullable<Item["sky"]>;
type Spell = NonNullable<Item["spells"]>[number];

const SKIES = {
	"clear-night": true,
	cloudy: true,
	exceptional: true,
	fog: true,
	hail: true,
	lightning: true,
	"lightning-rainy": true,
	partlycloudy: true,
	pouring: true,
	rainy: true,
	snowy: true,
	"snowy-rainy": true,
	sunny: true,
	windy: true,
	"windy-variant": true,
} satisfies Record<Sky, true>;

/** What there is besides the sky, by what the field calls it. */
const SPELLS: Record<string, Spell["what"]> = {
	rain: "rain",
	snow: "snow",
	sleet: "sleet",
	"rain or snow": "rain_or_snow",
	hail: "hail",
	thunder: "thunder",
	storm: "storm",
	fog: "fog",
	sun: "sun",
	wind: "wind",
	frost: "frost",
};

/** How much of it, likewise. */
const AMOUNTS: Record<string, NonNullable<Spell["amount"]>> = {
	no: "none",
	"a little": "trace",
	light: "light",
	heavy: "heavy",
};

const TIME =
	/^(\d{4}-\d{2}-\d{2})(?: +(morning|afternoon|evening|night))? *: */;
const DEGREES = /^(?:(from|up to) +)?(-?\d+)$/;
const RANGE = /^(-?\d+) to (-?\d+)$/;

function nameOf(table: Record<string, string>, value: string): string {
	return Object.keys(table).find((name) => table[name] === value) ?? value;
}

/** The weather at one time, as its field shows it. */
export function weatherText(item: Item): string {
	const { iso, part, sky, degrees, low, high } = item;
	const parts: string[] = sky ? [sky] : [];
	if (degrees != null) parts.push(String(degrees));
	else if (low != null && high != null) parts.push(`${low} to ${high}`);
	else if (low != null) parts.push(`from ${low}`);
	else if (high != null) parts.push(`up to ${high}`);
	const things = (item.spells ?? []).map(({ what, amount }) =>
		[amount && nameOf(AMOUNTS, amount), nameOf(SPELLS, what)]
			.filter(Boolean)
			.join(" "),
	);
	if (things.length) parts.push(`with ${things.join(" and ")}`);
	const said = parts.join(", ");
	return iso ? `${part ? `${iso} ${part}` : iso}: ${said}` : said;
}

function toSpell(text: string, was?: Spell): Spell | null {
	const amount = Object.keys(AMOUNTS).find((one) => text.startsWith(`${one} `));
	const what = SPELLS[text.slice(amount ? amount.length + 1 : 0)];
	if (!what) return null;
	return {
		...(was?.what === what ? was : {}),
		what,
		amount: amount ? (AMOUNTS[amount] ?? null) : null,
	};
}

function toItem(text: string, was?: Item): Item | null {
	const time = TIME.exec(text);
	const [said = "", things] = text
		.slice(time?.[0].length ?? 0)
		.split(/(?:, *|^)with +/);
	const spells = (things?.split(/ +and +/) ?? []).map((thing, n) =>
		toSpell(thing, was?.spells?.[n]),
	);
	const item: Item = {
		...was,
		iso: time?.[1] ?? null,
		part: (time?.[2] ?? null) as Item["part"],
		sky: null,
		degrees: null,
		low: null,
		high: null,
		spells: spells.filter((spell) => spell !== null),
	};
	if (item.spells?.length !== spells.length) return null;
	for (const part of said ? said.split(/ *, */) : []) {
		const [, only, degrees] = DEGREES.exec(part) ?? [];
		const [, low, high] = RANGE.exec(part) ?? [];
		if (part in SKIES) item.sky = part as Sky;
		else if (low && high)
			Object.assign(item, { low: Number(low), high: Number(high) });
		else if (!degrees) return null;
		else if (!only) item.degrees = Number(degrees);
		else if (only === "from") item.low = Number(degrees);
		else item.high = Number(degrees);
	}
	return said || things ? item : null;
}

/** The weather from its field's text, or null when a part of it is neither a sky, nor degrees, nor
 * what comes with them. What the field does not show, such as when it rains, stays as it `was`. */
export function toWeather(text: string, was?: Weather): Weather | null {
	const [, times = "", place] = /^(.*?)(?: +in +([^;]+))?$/.exec(text) ?? [];
	const parts = times.split(/ *; */);
	const [first, ...rest] = parts
		.map((part, n) => toItem(part, was?.items[n]))
		.filter((item) => item !== null);
	if (!first || rest.length !== parts.length - 1) return null;
	return {
		...was,
		type: "weather",
		items: [first, ...rest],
		place: place ?? null,
	};
}
