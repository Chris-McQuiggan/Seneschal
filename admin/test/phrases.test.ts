import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
	HaSentencesOut,
	HomeAssistantSaysOut,
	MeaningIn,
	SentenceTryOut,
} from "../src/api/types";
import { resetSession } from "../src/session";
import PhrasesView from "../src/views/PhrasesView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const COSY = { says: ["make it cosy"], means: "activate the cosy scene" };

const HA: HaSentencesOut = {
	release: "2026.12",
	ha_version: "2026.12.3",
	topics: [
		{
			topic: "lights",
			examples: [{ say: "Turn on the kitchen lights", intent: "HassTurnOn" }],
		},
	],
	intents: [
		{ intent: "HassNew", sentences: ["do a new thing"] },
		{
			intent: "HassTurnOn",
			sentences: ["<turn> on {name}", "light up {area}"],
		},
	],
};

function says(over: Partial<HomeAssistantSaysOut> = {}): HomeAssistantSaysOut {
	return {
		status: "understood",
		source: "builtin",
		intent: "HassTurnOn",
		values: { name: "cosy" },
		unknown: {},
		...over,
	};
}

function tried(over: Partial<SentenceTryOut> = {}): SentenceTryOut {
	return {
		person: null,
		meaning: null,
		matches: [],
		home_assistant: null,
		ends: null,
		...over,
	};
}

function core(over: Parameters<typeof fakeCore>[0] = {}) {
	return fakeCore({
		"GET /setup": { status: 200, body: { needs_account: false } },
		"GET /session": { status: 200, body: SESSION },
		"GET /phrases": {
			status: 200,
			body: { phrases: [COSY], languages: ["en"] },
		},
		"GET /sentences/home-assistant/en": { status: 200, body: HA },
		"POST /phrases/check": {
			status: 200,
			body: { tool: null, home_assistant: says(), ends: null },
		},
		...over,
	});
}

async function page() {
	const { wrapper } = await mountAt("/phrases", PhrasesView);
	await flushPromises();
	return wrapper;
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Phrases page", () => {
	it("says what each phrase would do, and adds one", async () => {
		const tea = { says: ["tea time", "brew up"], means: "set a tea timer" };
		const calls = core({
			"POST /phrases/check": (call) => ({
				status: 200,
				body:
					(call.body as MeaningIn).means === tea.means
						? { tool: "timers.start", home_assistant: null, ends: null }
						: { tool: null, home_assistant: says(), ends: null },
			}),
			"PUT /phrases": {
				status: 200,
				body: { phrases: [COSY, tea], languages: ["en"] },
			},
		});
		const wrapper = await page();
		expect(wrapper.get('[data-test="phrase-check"]').text()).toBe(
			"Home Assistant understands: Turn on, open, lock or run (name: cosy).",
		);
		const save = wrapper.get('[data-test="save-phrases"]');
		expect(save.attributes("disabled")).toBeDefined();
		await wrapper.get('[data-test="add-phrase"]').trigger("click");
		const row = wrapper.findAll('[data-test="phrase"]')[1]!;
		await row
			.get('[data-test="says"] textarea')
			.setValue("tea time\n\nbrew up");
		const means = row.get('[data-test="means"] input');
		await means.setValue(tea.means);
		await means.trigger("blur");
		await flushPromises();
		expect(row.get('[data-test="phrase-check"]').text()).toBe(
			"This runs timers.start.",
		);
		// What was said of the old meaning goes as soon as it is changed.
		await means.setValue("something else");
		expect(row.find('[data-test="phrase-check"]').exists()).toBe(false);
		await means.setValue(tea.means);
		await save.trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ phrases: [COSY, tea] });
		expect(wrapper.text()).toContain("Saved, and used from now on.");
	});

	it("removes a phrase, and keeps the page as it is when saving fails", async () => {
		const calls = core({
			"POST /phrases/check": { status: 500, body: {} },
			"PUT /phrases": {
				status: 422,
				body: { error: { code: "invalid_phrase", message: "“x” is wrong." } },
			},
		});
		const wrapper = await page();
		expect(wrapper.find('[data-test="phrase-check"]').exists()).toBe(false);
		await wrapper.get('[data-test="remove-phrase"]').trigger("click");
		await wrapper.get('[data-test="save-phrases"]').trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ phrases: [] });
		expect(wrapper.text()).toContain("“x” is wrong.");
	});

	it.each([
		[says({ source: "custom" }), "a sentence file of yours"],
		[says({ source: "trigger", intent: "" }), "starts an automation"],
		[
			says({ status: "unknown", values: {}, unknown: { name: "lampp" } }),
			"nothing called “lampp”",
		],
		[says({ status: "no_match", source: null, intent: "" }), "None of Home"],
		[says({ status: "silent", source: null, intent: "" }), "did not say"],
		[says({ intent: "HassNew", values: {} }), "understands: HassNew."],
	])(
		"says what Home Assistant makes of a request (%#)",
		async (given, text) => {
			core({
				"POST /phrases/check": {
					status: 200,
					body: { tool: null, home_assistant: given, ends: null },
				},
			});
			const wrapper = await page();
			expect(wrapper.get('[data-test="phrase-check"]').text()).toContain(text);
		},
	);

	it("says that a phrase ends the conversation", async () => {
		core({
			"POST /phrases/check": {
				status: 200,
				body: { tool: null, home_assistant: null, ends: "always" },
			},
			"POST /sentences/try": {
				status: 200,
				body: tried({ home_assistant: says(), ends: "listening" }),
			},
		});
		const wrapper = await page();
		expect(wrapper.get('[data-test="phrase-check"]').text()).toBe(
			"This ends the conversation.",
		);
		const card = wrapper.get('[data-test="try"]');
		await card.get("input").setValue("stop");
		await card.get("form").trigger("submit");
		await flushPromises();
		const result = card.get('[data-test="try-result"]').text();
		expect(result).toContain("while the character is listening for more");
		expect(result).toContain("goes to Home Assistant");
	});

	it("tries a request, and an example of Home Assistant's", async () => {
		let answer = tried({
			person: "Sam",
			matches: [
				{ tool: "timers.start", arguments: { minutes: 10 } },
				{ tool: "clock.time", arguments: {} },
			],
		});
		const calls = core({
			"POST /sentences/try": () => ({ status: 200, body: answer }),
		});
		const wrapper = await page();
		const card = wrapper.get('[data-test="try"]');
		await card.get("input").setValue("it's Sam, ten minutes");
		await card.get("form").trigger("submit");
		await flushPromises();
		let result = card.get('[data-test="try-result"]').text();
		expect(result).toContain("Sam is taken to be speaking.");
		expect(result).toContain("This runs timers.start.");
		expect(result).toContain("minutes: 10");
		expect(result).toContain("less well: clock.time");
		answer = tried({ meaning: COSY.means, home_assistant: says() });
		await wrapper.get('[data-test="example"]').trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({
			text: "Turn on the kitchen lights",
			locale: "en",
		});
		result = card.get('[data-test="try-result"]').text();
		expect(result).toContain("treated as “activate the cosy scene”");
		expect(result).toContain("goes to Home Assistant");
		expect(result).toContain("Turn on, open, lock or run (name: cosy)");
	});

	it("lists every sentence built into Home Assistant, and searches them", async () => {
		core({
			"GET /sentences/home-assistant/en": {
				status: 200,
				body: { ...HA, ha_version: "2027.1.0" },
			},
		});
		const wrapper = await page();
		expect(wrapper.find('[data-test="intent"]').exists()).toBe(false);
		await wrapper.get('[data-test="every"]').trigger("click");
		expect(wrapper.findAll('[data-test="intent"]')).toHaveLength(2);
		expect(wrapper.get('[data-test="differs"]').text()).toContain("2027.1.0");
		const search = wrapper.get('[data-test="search"] input');
		await search.setValue("light up");
		const [only, ...rest] = wrapper.findAll('[data-test="intent"]');
		expect(rest).toHaveLength(0);
		expect(only!.findAll("li").map((li) => li.text())).toEqual([
			"light up {area}",
		]);
		await search.setValue("hassnew");
		expect(wrapper.get('[data-test="intent"]').text()).toContain("do a new");
	});

	it("says so when it cannot be read", async () => {
		core({
			"GET /phrases": {
				status: 500,
				body: { error: { code: "x", message: "Broken." } },
			},
		});
		expect((await page()).text()).toContain("Broken.");
	});
});
