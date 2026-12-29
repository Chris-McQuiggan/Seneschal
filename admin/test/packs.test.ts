import { describe, expect, it } from "vitest";
import { fallbackOf, lineCount, packText, parsePack } from "../src/packs";

describe("response packs", () => {
	it("reads a pack into groups of lines and writes it back", () => {
		const text = `{
	"_default": [
		{
			"say": "Done."
		}
	],
	"core.ha.done": [
		{
			"when": "facts.ha_speech != none",
			"say": [
				"{ha_speech}",
				"Very good."
			],
			"weight": 2
		}
	]
}
`;
		const pack = parsePack(text);
		expect(pack?.get("_default")).toEqual([
			{ say: ["Done."], when: "", weight: 1 },
		]);
		expect(pack?.get("core.ha.done")?.[0]).toEqual({
			say: ["{ha_speech}", "Very good."],
			when: "facts.ha_speech != none",
			weight: 2,
		});
		expect(pack && packText(pack)).toBe(text);
		expect(lineCount(pack?.get("core.ha.done"))).toBe(2);
		expect(lineCount(undefined)).toBe(0);
	});

	it("leaves out an empty condition and the default weight", () => {
		const pack = parsePack('{"a.b": [{"say": ["x"], "when": "  "}]}');
		expect(pack && JSON.parse(packText(pack))).toEqual({
			"a.b": [{ say: "x" }],
		});
	});

	it("refuses JSON it cannot edit as lines", () => {
		for (const text of [
			"not json",
			"[]",
			'{"a.b": {}}',
			'{"a.b": [1]}',
			'{"a.b": [{"say": 3}]}',
			'{"a.b": [{"say": [1]}]}',
			'{"a.b": [{"say": "x", "when": 1}]}',
			'{"a.b": [{"say": "x", "weight": "2"}]}',
			'{"a.b": [{"say": "x", "colour": "red"}]}',
		]) {
			expect(parsePack(text), text).toBeNull();
		}
		expect(parsePack('{"a.b": [{"say": "x", "when": null}]}')).not.toBeNull();
	});

	it("falls back as the responder does", () => {
		const keys = ["core.ha.error", "_default"];
		expect(fallbackOf("core.ha.error.timeout", keys)).toBe("core.ha.error");
		expect(fallbackOf("core.ha.error", keys)).toBe("core.ha.error");
		expect(fallbackOf("core.ha.done", keys)).toBe("_default");
		expect(fallbackOf("core.ha.done", ["ha"])).toBeNull();
		expect(fallbackOf("core.clock.time", keys, true)).toBeNull();
		expect(fallbackOf("core.ha.error.timeout", keys, true)).toBe(
			"core.ha.error",
		);
	});
});
