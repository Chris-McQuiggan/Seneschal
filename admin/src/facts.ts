// Outcome facts as the Responses page's preview edits them: each fact as one text an
// administrator can change, and back. The core checks every fact it is sent.
import type { FactSpec, PackPreviewOut } from "./api/types";
import { toWeather, type Weather, weatherText } from "./weather";

export type Fact = NonNullable<PackPreviewOut["facts"][string]>;
export type FactType = FactSpec["type"];

/** A fact's type, from its own `type` or, failing that, its fields. */
export function factType(fact: Fact): FactType {
	if (fact.type) return fact.type;
	if ("items" in fact) {
		const [first] = fact.items;
		if (first === undefined || typeof first === "string") return "list";
		if ("length_ms" in first) return "timers";
		return "name" in first ? "agenda" : "weather";
	}
	if ("area_id" in fact) return "room";
	if ("epoch_ms" in fact) return "instant";
	if ("iso" in fact) return "date";
	if ("ms" in fact) return "duration";
	return typeof fact.value === "number" ? "count" : "text";
}

/** The input type that suits a fact type. */
export function inputType(type: FactType): string {
	switch (type) {
		case "count":
		case "duration":
		case "number":
			return "number";
		case "instant":
			return "datetime-local";
		case "date":
			return "date";
		default:
			return "text";
	}
}

/** The wall-clock time at `ms` in `timeZone`, as UTC milliseconds, to the minute. */
function wallClock(ms: number, timeZone: string): number {
	const parts = new Intl.DateTimeFormat("en-GB", {
		timeZone,
		year: "numeric",
		month: "2-digit",
		day: "2-digit",
		hour: "2-digit",
		minute: "2-digit",
		hourCycle: "h23",
	}).formatToParts(ms);
	const get = (type: string) =>
		Number(parts.find((p) => p.type === type)?.value ?? 0);
	return Date.UTC(
		get("year"),
		get("month") - 1,
		get("day"),
		get("hour"),
		get("minute"),
	);
}

/** "YYYY-MM-DDTHH:mm" in `timeZone` as an instant, or null when it is not one. */
function fromWallClock(text: string, timeZone: string): number | null {
	const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(text);
	if (!m) return null;
	const [y, mo, d, h, mi] = m.slice(1).map(Number) as [
		number,
		number,
		number,
		number,
		number,
	];
	const wall = Date.UTC(y, mo - 1, d, h, mi);
	// Twice, so an offset that differs either side of a clock change settles.
	let ms = wall - (wallClock(wall, timeZone) - wall);
	ms = wall - (wallClock(ms, timeZone) - Math.floor(ms / 60_000) * 60_000);
	return ms;
}

/** What an agenda holds as its field shows it: "2026-01-02 15:00 overdue: ring the plumber",
 * "2026-01-02 until 15:00: Fair" for what has begun,
 * "2026-01-03 lunch: Leftovers" or "no day: paint the fence", with ";" between one and the next. */
const AGENDA_ITEM =
	/^(?:(\d{4}-\d{2}-\d{2})(?:( +until)? +(\d{2}:\d{2}))?|no day)( +overdue)?(?: +([^:]*[^:\s]))? *: *(.+)$/;
const NEXT_IN_AGENDA = /;\s*(?=\d{4}-\d{2}-\d{2}|no day\b)/;

type Agenda = Extract<Fact, { type?: "agenda" }>;

/** An agenda from its field's text, or null when a part of it has a day but no name. Where nothing
 * says a day, it is names alone: "milk; eggs". */
function toAgenda(text: string, timeZone: string): Agenda | null {
	if (!/^(?:\d{4}-\d{2}-\d{2}|no day)\b/.test(text)) {
		const names = text.split(";").map((part) => part.trim());
		return names.every(Boolean)
			? { type: "agenda", items: names.map((name) => agendaItem(name)) }
			: null;
	}
	const items = text
		.split(NEXT_IN_AGENDA)
		.map((part) => AGENDA_ITEM.exec(part.trim()));
	if (items.some((m) => m === null)) return null;
	return {
		type: "agenda",
		items: (items as RegExpExecArray[]).map((m) => ({
			...agendaItem(m[6] as string),
			iso: m[1] ?? null,
			slot: m[5] ?? null,
			[m[2] ? "until_ms" : "at_ms"]: m[3]
				? fromWallClock(`${m[1]}T${m[3]}`, timeZone)
				: null,
			late: m[4] !== undefined,
		})),
	};
}

function agendaItem(name: string): Agenda["items"][number] {
	return {
		iso: null,
		name,
		slot: null,
		at_ms: null,
		until_ms: null,
		late: false,
	};
}

/** Timers as their field shows them: "pasta 10:00 4:00 paused in Kitchen", the length each was
 * started for and what is left of it, with ";" between one and the next. */
const TIMER_ITEM =
	/^(?:(.+?) +)?(\d+(?::\d{2}){1,2}) +(\d+(?::\d{2}){1,2})( +paused)?(?: +in +(.+))?$/;

/** A length as a clock shows it: 4:00, or 1:30:00. */
function clock(ms: number): string {
	const seconds = Math.round(ms / 1000);
	const two = (n: number) => String(n).padStart(2, "0");
	const minutes = Math.floor(seconds / 60);
	return seconds < 3600
		? `${minutes}:${two(seconds % 60)}`
		: `${Math.floor(minutes / 60)}:${two(minutes % 60)}:${two(seconds % 60)}`;
}

function fromClock(text: string): number {
	return (
		text.split(":").reduce((sum, part) => sum * 60 + Number(part), 0) * 1000
	);
}

/** Timers from their field's text, or null when a part of it has no two lengths. */
function toTimers(text: string): Extract<Fact, { type?: "timers" }> | null {
	const items = text.split(";").map((part) => TIMER_ITEM.exec(part.trim()));
	if (items.some((m) => m === null)) return null;
	return {
		type: "timers",
		items: (items as RegExpExecArray[]).map((m) => ({
			name: m[1] ?? null,
			length_ms: fromClock(m[2] as string),
			left_ms: fromClock(m[3] as string),
			paused: m[4] !== undefined,
			room: m[5] ?? null,
		})),
	};
}

/** One of what a list, an agenda, timers or the weather hold, as their field shows it. */
function itemText(
	item: Extract<Fact, { items: unknown[] }>["items"][number],
	timeZone: string,
): string {
	if (typeof item === "string") return item;
	if (!("length_ms" in item)) {
		if (!("name" in item)) return weatherText(item);
		const ms = item.at_ms ?? item.until_ms;
		const at = ms == null ? null : localTime(ms, timeZone).slice(11);
		const until = at && item.at_ms == null && "until";
		const when = [item.iso ?? "no day", until, at, item.late && "overdue"];
		return `${[...when, item.slot].filter(Boolean).join(" ")}: ${item.name}`;
	}
	const { name, length_ms, left_ms, paused, room } = item;
	const parts = [name, clock(length_ms), clock(left_ms)];
	if (paused) parts.push("paused");
	if (room) parts.push("in", room);
	return parts.filter(Boolean).join(" ");
}

/** An instant as "YYYY-MM-DDTHH:mm" in `timeZone`. */
function localTime(ms: number, timeZone: string): string {
	return new Date(wallClock(ms, timeZone)).toISOString().slice(0, 16);
}

/** Whether an agenda is names alone, without a day or anything else that its field would show. */
function isOnlyNames(items: Agenda["items"]): boolean {
	return items.every(
		({ iso, slot, name }) =>
			!iso && !slot && !/;|^(?:\d{4}-\d{2}-\d{2}|no day)\b/.test(name),
	);
}

/** A fact as the text its field shows; an instant as the wall-clock time in `timeZone`, the
 * household's, in which the lines say it. */
export function editText(fact: Fact, timeZone = "UTC"): string {
	if ("items" in fact) {
		const type = factType(fact);
		const items = fact.items as Agenda["items"];
		const said =
			type === "agenda" && isOnlyNames(items)
				? items.map(({ name }) => name).join("; ")
				: fact.items
						.map((item) => itemText(item, timeZone))
						.join(type === "list" ? ", " : "; ");
		return "place" in fact && fact.place ? `${said} in ${fact.place}` : said;
	}
	if ("area_id" in fact) return fact.name;
	if ("epoch_ms" in fact) return localTime(fact.epoch_ms, timeZone);
	if ("iso" in fact) return fact.iso;
	if ("ms" in fact) return String(fact.ms / 1000);
	return String(fact.value);
}

/** The fact a field's text stands for, or null when the text is not one. `was` keeps what the
 * field does not show, such as a number's unit. */
export function fromText(
	type: FactType,
	text: string,
	was?: Fact,
	timeZone = "UTC",
): Fact | null {
	const value = text.trim();
	switch (type) {
		case "text":
			return { type, value: text };
		case "count": {
			const n = Number(value);
			return value && Number.isInteger(n) ? { type, value: n } : null;
		}
		case "number": {
			const unit = was && "unit" in was ? was.unit : null;
			return value && Number.isFinite(Number(value))
				? { type, value, unit: unit ?? null }
				: null;
		}
		case "duration": {
			const s = Number(value);
			return value && s >= 0 ? { type, ms: Math.round(s * 1000) } : null;
		}
		case "instant": {
			const ms = fromWallClock(value, timeZone);
			return ms === null ? null : { type, epoch_ms: ms };
		}
		case "date":
			return /^\d{4}-\d{2}-\d{2}$/.test(value) ? { type, iso: value } : null;
		case "room": {
			const area = value.toLowerCase().replace(/[^a-z0-9]+/g, "_");
			return value ? { type, area_id: area, name: value } : null;
		}
		case "agenda":
			return toAgenda(value, timeZone);
		case "timers":
			return toTimers(value);
		case "weather":
			return toWeather(
				value,
				was && factType(was) === type ? (was as Weather) : undefined,
			);
		case "list":
			return {
				type,
				items: text
					.split(",")
					.map((s) => s.trim())
					.filter(Boolean),
			};
	}
}
