import { describe, expect, it } from "vitest";
import {
	editText,
	type Fact,
	factType,
	fromText,
	inputType,
} from "../src/facts";

type WeatherItem = Extract<Fact, { type?: "weather" }>["items"][number];
type AgendaItem = Extract<Fact, { type?: "agenda" }>["items"][number];

function agenda(...items: Partial<AgendaItem>[]): Fact {
	const one = {
		iso: null,
		name: "",
		slot: null,
		at_ms: null,
		until_ms: null,
		late: false,
	};
	return { type: "agenda", items: items.map((item) => ({ ...one, ...item })) };
}

describe("preview facts", () => {
	it("knows a fact's type without its type field", () => {
		const cases: [Fact, string][] = [
			[{ items: ["a"] }, "list"],
			[{ items: [{ iso: "2026-01-02", name: "a" }] }, "agenda"],
			[{ items: [{ length_ms: 1, left_ms: 1 }] }, "timers"],
			[{ items: [{ iso: "2026-01-02", sky: "cloudy" }] }, "weather"],
			[{ items: [] }, "list"],
			[{ area_id: "k", name: "K" }, "room"],
			[{ epoch_ms: 0 }, "instant"],
			[{ iso: "2026-01-02" }, "date"],
			[{ ms: 1 }, "duration"],
			[{ value: 3 }, "count"],
			[{ value: "x" }, "text"],
			[{ type: "number", value: "2" }, "number"],
		];
		for (const [fact, type] of cases) expect(factType(fact)).toBe(type);
	});

	it("turns each type into a field's text and back", () => {
		const instant = fromText("instant", "2026-01-02T03:04");
		const cases: [Fact, string][] = [
			[{ type: "text", value: "hi" }, "hi"],
			[{ type: "count", value: 3 }, "3"],
			[{ type: "number", value: "2.5", unit: "kg" }, "2.5"],
			[{ type: "duration", ms: 90_000 }, "90"],
			[{ type: "date", iso: "2026-01-02" }, "2026-01-02"],
			[
				{ type: "room", area_id: "living_room", name: "Living room" },
				"Living room",
			],
			[{ type: "list", items: ["a", "b"] }, "a, b"],
			[
				agenda(
					{ iso: "2026-01-02", name: "Fish; chips: a pie", slot: "lunch" },
					{ iso: "2026-01-03", name: "Soup" },
				),
				"2026-01-02 lunch: Fish; chips: a pie; 2026-01-03: Soup",
			],
			[
				agenda(
					{ iso: "2026-01-02", name: "return the books", late: true },
					{
						iso: "2026-01-02",
						name: "ring the plumber",
						at_ms: Date.UTC(2026, 0, 2, 15),
						late: true,
					},
					{ name: "paint the fence" },
				),
				"2026-01-02 overdue: return the books; 2026-01-02 15:00 overdue: ring the plumber; no day: paint the fence",
			],
			[
				agenda(
					{
						iso: "2026-01-02",
						name: "Fair",
						until_ms: Date.UTC(2026, 0, 2, 15),
					},
					{
						iso: "2026-01-02",
						name: "Supper",
						at_ms: Date.UTC(2026, 0, 2, 18),
					},
				),
				"2026-01-02 until 15:00: Fair; 2026-01-02 18:00: Supper",
			],
			[
				agenda({ name: "milk" }, { name: "eggs: free-range" }),
				"milk; eggs: free-range",
			],
			[agenda({ name: "a; b" }, { name: "c" }), "no day: a; b; no day: c"],
			[
				{
					type: "timers",
					items: [
						{
							name: "beef lasagne",
							length_ms: 5_400_000,
							left_ms: 4_205_000,
							paused: false,
							room: null,
						},
						{
							name: null,
							length_ms: 600_000,
							left_ms: 5_000,
							paused: true,
							room: "Living room",
						},
					],
				},
				"beef lasagne 1:30:00 1:10:05; 10:00 0:05 paused in Living room",
			],
			[instant as Fact, "2026-01-02T03:04"],
		];
		for (const [fact, text] of cases) {
			expect(editText(fact)).toBe(text);
			expect(fromText(factType(fact), text, fact)).toEqual(fact);
		}
		expect(fromText("number", "1", { type: "text", value: "x" })).toEqual({
			type: "number",
			value: "1",
			unit: null,
		});
	});

	it("shows the weather in words, and keeps what they leave out", () => {
		const rain = { what: "rain", amount: "light", from_ms: 5 } as const;
		const cases: [string, WeatherItem[], string?][] = [
			["cloudy, 4 to 11", [{ sky: "cloudy", low: 4, high: 11 }]],
			["-3, with frost", [{ degrees: -3, spells: [{ what: "frost" }] }]],
			[
				"2026-01-02 evening: rainy, from 4, with light rain and a little fog",
				[
					{
						iso: "2026-01-02",
						part: "evening",
						sky: "rainy",
						low: 4,
						wind: 30,
						spells: [rain, { what: "fog", amount: "trace" }],
					},
				],
			],
			[
				"2026-01-02: up to 9; 2026-01-03: with no rain or snow in New York",
				[
					{ iso: "2026-01-02", high: 9 },
					{
						iso: "2026-01-03",
						spells: [{ what: "rain_or_snow", amount: "none" }],
					},
				],
				"New York",
			],
		];
		for (const [text, [first, ...rest], place] of cases) {
			const fact = {
				type: "weather",
				items: [first as WeatherItem, ...rest],
				place: place ?? null,
			} satisfies Fact;
			expect(editText(fact)).toBe(text);
			expect(fromText("weather", text, fact)).toMatchObject(fact);
		}
		const [text, items] = cases[2] as [string, WeatherItem[]];
		const was = { items: [items[0] as WeatherItem] } satisfies Fact;
		const changed = fromText("weather", text.replace("light", "heavy"), was);
		expect(changed).toMatchObject({
			items: [{ wind: 30, spells: [{ ...rain, amount: "heavy" }, {}] }],
		});
		// Of something else than rain, when that starts is not known.
		const snow = fromText("weather", text.replace("light rain", "snow"), was);
		expect(snow).toMatchObject({ items: [{ wind: 30 }] });
		expect(JSON.stringify(snow)).not.toContain("from_ms");
	});

	it("reads and shows instants in the household's time zone", () => {
		const cases: [string, string, number][] = [
			["Europe/London", "2026-06-01T07:45", Date.UTC(2026, 5, 1, 6, 45)],
			["Europe/London", "2026-01-02T07:45", Date.UTC(2026, 0, 2, 7, 45)],
			["America/New_York", "2026-03-08T12:00", Date.UTC(2026, 2, 8, 16, 0)],
			["Asia/Kolkata", "2026-03-08T00:30", Date.UTC(2026, 2, 7, 19, 0)],
		];
		for (const [zone, text, ms] of cases) {
			expect(fromText("instant", text, undefined, zone)).toEqual({
				type: "instant",
				epoch_ms: ms,
			});
			expect(editText({ type: "instant", epoch_ms: ms }, zone)).toBe(text);
		}
	});

	it("refuses text that is not a fact of its type", () => {
		for (const [type, text] of [
			["count", "1.5"],
			["count", ""],
			["number", "many"],
			["duration", "-1"],
			["instant", "soon"],
			["date", "2 Jan"],
			["room", " "],
			["agenda", ""],
			["agenda", "Soup; "],
			["agenda", "no day"],
			["agenda", "2026-01-02 lunch"],
			["agenda", "2026-01-02: Soup; 2026-01-03"],
			["timers", ""],
			["timers", "pasta 10:00"],
			["timers", "pasta 10:00 4:00; rice"],
			["weather", ""],
			["weather", "2026-01-02:"],
			["weather", "lovely"],
			["weather", "cloudy, warm"],
			["weather", "cloudy, with frogs"],
			["weather", "cloudy, with light rain and frogs"],
			["weather", "cloudy; "],
			["weather", "tomorrow: cloudy"],
		] as const) {
			expect(fromText(type, text), `${type} ${text}`).toBeNull();
		}
	});

	it("gives each type a field that suits it", () => {
		expect(inputType("count")).toBe("number");
		expect(inputType("duration")).toBe("number");
		expect(inputType("number")).toBe("number");
		expect(inputType("instant")).toBe("datetime-local");
		expect(inputType("date")).toBe("date");
		expect(inputType("list")).toBe("text");
		expect(inputType("agenda")).toBe("text");
		expect(inputType("timers")).toBe("text");
		expect(inputType("weather")).toBe("text");
	});
});
