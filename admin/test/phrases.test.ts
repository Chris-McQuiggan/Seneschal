import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
	HaSentencesOut,
	HomeAssistantSaysOut,
	MeaningIn,
	MeaningOut,
	RequestDoesOut,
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
		home_assistant: [],
		ends: null,
		again: false,
		last_resort: null,
		requests: [],
		...over,
	};
}

/** What a phrase's meaning would do. */
function checked(over: Partial<MeaningOut> = {}): MeaningOut {
	return {
		tool: null,
		home_assistant: [],
		ends: null,
		again: false,
		last_resort: null,
		requests: [],
		...over,
	};
}

/** The small talk module's settings, as the core gives them. */
function talk(own: unknown[], enabled = true) {
	return { value: { own }, json_schema: {}, module: { enabled } };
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
		"GET /modules/core.skill.chat/settings": {
			status: 200,
			body: talk([]),
		},
		"POST /phrases/check": {
			status: 200,
			body: checked({ home_assistant: [says()] }),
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
						? checked({ tool: "core.timers.start" })
						: checked({ home_assistant: [says()] }),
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
			"This runs core.timers.start.",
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
		[
			says({ asks: "turn on the cosy lamp" }),
			"asked: “turn on the cosy lamp”. Home Assistant understands: Turn on",
		],
		[
			says({ status: "kept", instead: "core.ha.no_match.later" }),
			"something for a time of day needs an automation",
		],
		[
			says({
				status: "kept",
				instead: "core.ha.error.no_valid_targets",
				unknown: { name: "disco ball" },
			}),
			"which has nothing called “disco ball”",
		],
		[says({ status: "kept", instead: "core.ha.no_match" }), "could misread it"],
		[says({ intent: "HassNew", values: {} }), "understands: HassNew."],
	])(
		"says what Home Assistant makes of a request (%#)",
		async (given, text) => {
			core({
				"POST /phrases/check": {
					status: 200,
					body: checked({ home_assistant: [given] }),
				},
			});
			const wrapper = await page();
			expect(wrapper.get('[data-test="phrase-check"]').text()).toContain(text);
		},
	);

	it("edits the administrator's own small talk", async () => {
		const fairest = {
			id: "fairest",
			language: "en",
			says: ["who's the fairest"],
			replies: ["You are, {person}.", "You are."],
		};
		const calls = core({
			"GET /modules/core.skill.chat/settings": {
				status: 200,
				body: talk([fairest], false),
			},
			"PUT /modules/core.skill.chat/settings": (call) => ({
				status: 200,
				body: { ...talk([]), value: (call.body as { value: object }).value },
			}),
		});
		const wrapper = await page();
		const card = wrapper.get('[data-test="small-talk"]');
		expect(card.find('[data-test="talk-off"]').exists()).toBe(true);
		const save = card.get('[data-test="save-talk"]');
		expect(save.attributes("disabled")).toBeDefined();
		await card.get('[data-test="add-talk"]').trigger("click");
		const row = card.findAll('[data-test="talk"]')[1]!;
		await row.get('[data-test="talk-says"] textarea').setValue("boo\n");
		await row
			.get('[data-test="talk-replies"] textarea')
			.setValue("Eek!\n\nOh, it's you.");
		await save.trigger("click");
		await flushPromises();
		const sent = calls.at(-1)?.body as {
			value: { own: { id: string }[] };
		};
		expect(sent.value.own[0]).toEqual(fairest);
		expect(sent.value.own[1]).toEqual({
			id: expect.stringMatching(/^e[0-9a-f]{12}$/),
			language: "en",
			says: ["boo"],
			replies: ["Eek!", "Oh, it's you."],
		});
		expect(card.text()).toContain("Saved, and used from now on.");
		expect(card.find('[data-test="talk-off"]').exists()).toBe(false);
		await card.get('[data-test="remove-talk"]').trigger("click");
		expect(card.findAll('[data-test="talk"]')).toHaveLength(1);
	});

	it("says why small talk was not saved", async () => {
		core({
			"PUT /modules/core.skill.chat/settings": {
				status: 422,
				body: {
					error: {
						code: "invalid_settings",
						message: "These settings have problems.",
						problems: [{ path: "own", message: "“x” is already there." }],
					},
				},
			},
		});
		const wrapper = await page();
		const card = wrapper.get('[data-test="small-talk"]');
		await card.get('[data-test="add-talk"]').trigger("click");
		await card.get('[data-test="talk-says"] textarea').setValue("x");
		await card.get('[data-test="save-talk"]').trigger("click");
		await flushPromises();
		expect(card.text()).toContain("“x” is already there.");
	});

	it("says that a phrase ends the conversation", async () => {
		core({
			"POST /phrases/check": {
				status: 200,
				body: checked({ ends: "always" }),
			},
			"POST /sentences/try": {
				status: 200,
				body: tried({
					home_assistant: [says()],
					ends: "listening",
					last_resort: "core.chat.thanks",
				}),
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
		expect(result).toContain(
			"does not understand it, this runs core.chat.thanks",
		);
		expect(result).toContain("goes to Home Assistant");
	});

	it("says that a phrase asks for the last reply again", async () => {
		let tool: string | null = null;
		core({
			"POST /phrases/check": () => ({
				status: 200,
				body: checked({ tool, again: true }),
			}),
			"POST /sentences/try": () => ({
				status: 200,
				body: tried({
					again: true,
					matches: tool ? [{ tool, arguments: {} }] : [],
				}),
			}),
		});
		const only =
			"This says the last reply again, if there was one in the last five minutes.";
		for (tool of [null, "core.recipe.read"]) {
			const text = tool ? `${only} Otherwise: This runs ${tool}.` : only;
			const wrapper = await page();
			const phrase = wrapper.get('[data-test="phrase-check"]').text();
			expect(phrase.replace(/\s+/g, " ")).toBe(text);
			const card = wrapper.get('[data-test="try"]');
			await card.get("input").setValue("say that again");
			await card.get("form").trigger("submit");
			await flushPromises();
			const result = card.get('[data-test="try-result"]').findAll("p");
			expect(result.map((p) => p.text()).join(" ")).toBe(text);
		}
	});

	it("tries a request, and an example of Home Assistant's", async () => {
		let answer = tried({
			person: "Sam",
			matches: [
				{ tool: "core.timers.start", arguments: { minutes: 10 } },
				{ tool: "core.clock.time", arguments: {} },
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
		expect(result).toContain("This runs core.timers.start.");
		expect(result).toContain("minutes: 10");
		expect(result).toContain("tried next: core.clock.time");
		answer = tried({ meaning: COSY.means, home_assistant: [says()] });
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

	it("tries a request for several things, and one that nobody passes on", async () => {
		let answer = tried({
			home_assistant: [
				says({ asks: "turn off the kitchen lights", intent: "HassTurnOff" }),
				says({
					status: "kept",
					instead: "core.ha.error.no_valid_targets",
					unknown: { name: "disco ball" },
				}),
			],
		});
		core({
			"POST /sentences/try": () => ({ status: 200, body: answer }),
		});
		const wrapper = await page();
		const card = wrapper.get('[data-test="try"]');
		async function result(): Promise<string> {
			await card.get("input").setValue("anything");
			await card.get("form").trigger("submit");
			await flushPromises();
			const lines = card.get('[data-test="try-result"]').findAll("p");
			return lines.map((p) => p.text()).join(" ");
		}
		expect(await result()).toMatch(
			/goes to Home Assistant\..*asked: “turn off the kitchen lights”\..*has nothing called “disco ball”/,
		);
		answer = tried({
			home_assistant: [
				says({ status: "kept", instead: "core.ha.no_match.rule" }),
			],
		});
		expect(await result()).toMatch(
			/^No sentence of Seneschal's matches\. This is not passed on/,
		);
		// Small talk is sure to answer what Home Assistant is not asked.
		answer = tried({ last_resort: "core.chat.who" });
		expect(await result()).toBe("This runs core.chat.who.");
	});

	it("says what each of several requests in one would do", async () => {
		const requests: RequestDoesOut[] = [
			{
				said: "turn off the lights",
				tool: null,
				home_assistant: [says({ intent: "HassTurnOff", values: {} })],
				last_resort: null,
			},
			{
				said: "play some jazz",
				tool: "core.music.play",
				home_assistant: [],
				last_resort: null,
			},
			{
				said: "tell me a joke",
				tool: null,
				home_assistant: [says({ status: "no_match", source: null })],
				last_resort: "core.chat.joke",
			},
		];
		core({
			"POST /phrases/check": { status: 200, body: checked({ requests }) },
			"POST /sentences/try": {
				status: 200,
				body: tried({ person: "Sam", requests }),
			},
		});
		const wrapper = await page();
		const card = wrapper.get('[data-test="try"]');
		await card.get("input").setValue("anything");
		await card.get("form").trigger("submit");
		await flushPromises();
		const result = card.get('[data-test="try-result"]');
		expect(result.text()).toContain("Sam is taken to be speaking.");
		for (const shown of [result, wrapper.get('[data-test="phrase-check"]')]) {
			const text = shown.text();
			expect(text).toContain("These are 3 requests in one");
			// Only of the parts is said where they go.
			expect(text).not.toContain("No sentence of Seneschal's");
			const [lights, jazz, joke, ...rest] = shown.findAll("li");
			expect(rest).toHaveLength(0);
			expect(lights!.text()).toMatch(
				/^“turn off the lights”:\s+Home Assistant understands: Turn off/,
			);
			expect(jazz!.text()).toMatch(
				/^“play some jazz”:\s+This runs core\.music\.play\.$/,
			);
			expect(joke!.text()).toMatch(
				/None of Home.*does not understand it, this runs core\.chat\.joke\.$/,
			);
		}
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
