import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VAutocomplete, VTextField } from "vuetify/components";
import type {
	CharacterOut,
	ShippedCharacterOut,
	VoicesOut,
} from "../src/api/types";
import { player } from "../src/media";
import { resetSession } from "../src/session";
import CharactersView from "../src/views/CharactersView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const ALPHA: CharacterOut = {
	character: {
		id: "alpha",
		name: "Alpha",
		port: 10700,
		language: "en",
		pronouns: "she/her",
		description: "Keeps the house.",
		accent: "#aa3355",
		voice: { name: "en_GB-a-medium", speaker: null, volume: 1 },
		lore: "",
	},
	running: true,
	problem: null,
	ha_problems: ["no Home Assistant pipeline uses this character"],
	renamed: true,
};
const BRAVO: CharacterOut = {
	character: { id: "bravo", name: "Bravo", port: 10701 },
	running: false,
	problem: "port 10701: Address in use",
	ha_problems: [],
	renamed: false,
};
const VOICES: VoicesOut = {
	listed: true,
	voices: [
		{ name: "de_DE-c-low", languages: ["de_DE"] },
		{ name: "en_GB-a-medium", languages: ["en_GB"], speakers: [] },
		{ name: "en_US-b-medium", languages: ["en_US"], speakers: ["p1", "p2"] },
	],
};

type Wrapper = Awaited<ReturnType<typeof mountAt>>["wrapper"];

function inDialog(selector: string) {
	const found = document.querySelector<HTMLElement>(
		`.v-overlay__content ${selector}`,
	);
	if (!found) throw new Error(`nothing matches ${selector}`);
	return found;
}

async function type(wrapper: Wrapper, label: string, value: string) {
	const field = wrapper
		.findAllComponents(VTextField)
		.find((f) => f.props("label") === label);
	if (!field) throw new Error(`no field ${label}`);
	field.vm.$emit("update:modelValue", value);
	await flushPromises();
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	resetSession();
});

describe("the Characters page", () => {
	it("lists characters with their state", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA, BRAVO] },
			"GET /voices": { status: 200, body: VOICES },
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		const alpha = wrapper.find('[data-character="alpha"]');
		expect(alpha.text()).toContain("she/her");
		expect(alpha.text()).toContain("Listening on port 10700");
		expect(alpha.text()).toContain("Keeps the house.");
		expect(alpha.text()).toContain("Run Set up in Home Assistant again.");
		expect(alpha.text()).toContain("no Home Assistant pipeline");
		expect(alpha.attributes("style")).toContain("border-left");
		expect(alpha.find('[data-test="responses"]').attributes("href")).toBe(
			"/characters/alpha/responses",
		);
		const bravo = wrapper.find('[data-character="bravo"]');
		expect(bravo.text()).toContain("Not listening");
		expect(bravo.text()).toContain("Address in use");
	});

	it("shows portraits and adds a character from the shipped cast", async () => {
		const bramblewick: ShippedCharacterOut = {
			character: {
				id: "bramblewick",
				name: "Bramblewick",
				description: "Gardener.",
			},
			packs: ["en"],
			portrait: true,
		};
		let shipped = [bramblewick];
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [{ ...ALPHA, portrait: true }] },
			"GET /voices": { status: 200, body: VOICES },
			"GET /shipped-characters": () => ({ status: 200, body: shipped }),
			"POST /shipped-characters/bramblewick": () => {
				shipped = [];
				return {
					status: 201,
					body: {
						...BRAVO,
						character: { id: "bramblewick", name: "Bramblewick", port: 10701 },
					},
				};
			},
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		expect(
			wrapper.find('[data-character="alpha"] [data-test="portrait"]').exists(),
		).toBe(true);
		const cast = wrapper.find('[data-test="cast"]');
		expect(cast.text()).toContain("Bramblewick");
		expect(cast.text()).toContain("Gardener.");
		await cast.find('[data-test="add-shipped"]').trigger("click");
		await flushPromises();
		expect(
			calls.some(
				(c) =>
					c.method === "POST" && c.path === "/shipped-characters/bramblewick",
			),
		).toBe(true);
		expect(wrapper.find('[data-test="cast-added"]').text()).toContain(
			"Bramblewick is here",
		);
		expect(wrapper.find('[data-test="cast"]').exists()).toBe(false);
	});

	it("adds a character, choosing a voice that fits its language", async () => {
		const play = vi.spyOn(player, "play").mockResolvedValue(undefined);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA] },
			"GET /voices": { status: 200, body: VOICES },
			"POST /characters": { status: 201, body: BRAVO },
			"POST /voices/preview": { status: 200, body: "RIFF" },
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		await wrapper.find('[data-test="add"]').trigger("click");
		await flushPromises();
		await type(wrapper, "Name", "Bravo");
		await type(wrapper, "Language", "en_US");
		const voice = wrapper.findComponent(VAutocomplete);
		expect(
			(voice.props("items") as { name: string }[]).map((v) => v.name),
		).toEqual(["en_GB-a-medium", "en_US-b-medium"]);
		voice.vm.$emit("update:modelValue", "en_US-b-medium");
		await flushPromises();
		expect(document.body.textContent).toContain("Speaker");
		inDialog('[data-test="preview"]').click();
		await flushPromises();
		expect(play).toHaveBeenCalledOnce();
		expect(calls.find((c) => c.path === "/voices/preview")?.body).toEqual({
			text: "Hello, I am Bravo. How can I help?",
			voice: { name: "en_US-b-medium", speaker: null, volume: 1 },
			language: "en_US",
		});
		inDialog('[data-test="save"]').click();
		await flushPromises();
		const post = calls.find(
			(c) => c.method === "POST" && c.path === "/characters",
		);
		expect(post?.body).toMatchObject({
			name: "Bravo",
			language: "en_US",
			accent: null,
			voice: { name: "en_US-b-medium" },
		});
		expect(calls.filter((c) => c.path === "/characters").length).toBe(3);
	});

	it("edits a character and shows why saving failed", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA] },
			"GET /voices": { status: 200, body: { listed: false, voices: [] } },
			"PUT /characters/alpha": {
				status: 422,
				body: {
					error: { code: "invalid", message: "1 problems in the request." },
				},
			},
			"POST /voices/preview": {
				status: 503,
				body: {
					error: {
						code: "speech_unavailable",
						message: "No server can speak it.",
					},
				},
			},
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		await wrapper.find('[data-test="edit"]').trigger("click");
		await flushPromises();
		expect(document.body.textContent).toContain("type the voice's name");
		await type(wrapper, "Voice", "en_GB-own-voice");
		await type(wrapper, "Accent colour", "#112233");
		inDialog('[data-test="preview"]').click();
		await flushPromises();
		expect(document.body.textContent).toContain("No server can speak it.");
		inDialog('[data-test="save"]').click();
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toMatchObject({
			name: "Alpha",
			pronouns: "she/her",
			accent: "#112233",
			voice: { name: "en_GB-own-voice" },
		});
		expect(document.body.textContent).toContain("1 problems in the request.");
	});

	it("deletes a character after asking, and shows refusals", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA, BRAVO] },
			"GET /voices": { status: 500 },
			"DELETE /characters/bravo": { status: 204 },
			"DELETE /characters/alpha": {
				status: 409,
				body: {
					error: {
						code: "last_character",
						message: "Seneschal needs at least one character.",
					},
				},
			},
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		await wrapper
			.find('[data-character="bravo"] [data-test="delete"]')
			.trigger("click");
		await flushPromises();
		expect(document.body.textContent).toContain("Delete Bravo?");
		expect(document.body.textContent).toContain(
			"remove them from the Setup page",
		);
		inDialog('[data-test="confirm-delete"]').click();
		await flushPromises();
		expect(
			calls.some(
				(c) => c.method === "DELETE" && c.path === "/characters/bravo",
			),
		).toBe(true);
		await wrapper
			.find('[data-character="alpha"] [data-test="delete"]')
			.trigger("click");
		await flushPromises();
		inDialog('[data-test="confirm-delete"]').click();
		await flushPromises();
		expect(wrapper.text()).toContain("Seneschal needs at least one character.");
	});

	it("checks a character's voice on each server", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA, BRAVO] },
			"GET /voices": { status: 200, body: VOICES },
			"POST /characters/alpha/voice-check": {
				status: 200,
				body: {
					checks: [
						{
							server: "tcp://a.example:10200",
							listed: true,
							ready: true,
							first_audio_ms: 812,
						},
						{ server: "tcp://b.example:10200", listed: false, ready: false },
						{
							server: "tcp://c.example:10200",
							listed: false,
							ready: false,
							problem: "TimeoutError",
						},
						{
							server: "tcp://d.example:10200",
							listed: true,
							ready: false,
							problem: "no audio",
						},
					],
				},
			},
			"POST /characters/bravo/voice-check": {
				status: 503,
				body: {
					error: {
						code: "speech_unavailable",
						message: "The text-to-speech module cannot check voices.",
					},
				},
			},
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		await wrapper
			.find('[data-character="alpha"] [data-test="check-voice"]')
			.trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.path === "/characters/alpha/voice-check")).toBe(
			true,
		);
		const text = (server: string) =>
			wrapper.find(`[data-check="tcp://${server}.example:10200"]`).text();
		expect(text("a")).toContain("Ready: first audio after 812 ms");
		expect(text("b")).toContain("Does not offer this voice");
		expect(text("c")).toContain("Could not be asked: TimeoutError");
		expect(text("d")).toContain("did not speak it: no audio");
		await wrapper
			.find('[data-character="bravo"] [data-test="check-voice"]')
			.trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-character="bravo"]').text()).toContain(
			"cannot check voices",
		);
	});

	it("sets what a character may use", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": {
				status: 200,
				body: [
					{
						...ALPHA,
						character: {
							...ALPHA.character,
							permissions: {
								denied_skills: ["skill.gone"],
								denied_tools: ["core.ha.delegate"],
							},
						},
					},
				],
			},
			"GET /voices": { status: 200, body: VOICES },
			"GET /skills": {
				status: 200,
				body: [
					{
						id: "core.skill.clock",
						running: true,
						tools: [
							{
								id: "core.clock.time",
								description: "Say the time",
								read_only: true,
							},
						],
					},
					{
						id: "core.skill.homeassistant",
						running: false,
						tools: [
							{
								id: "core.ha.delegate",
								description: "Pass a request to Home Assistant",
								read_only: false,
							},
						],
					},
				],
			},
			"PUT /characters/alpha": { status: 200, body: ALPHA },
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		await wrapper.find('[data-test="edit"]').trigger("click");
		await flushPromises();
		inDialog('[data-test="permissions"] button').click();
		await flushPromises();
		const text = document.body.textContent ?? "";
		expect(text).toContain("core.skill.homeassistant (not running)");
		expect(text).toContain("Say the time");
		expect(text).toContain(
			"Also denied, though no running skill offers them: skill.gone.",
		);
		const box = (selector: string) =>
			inDialog(`${selector} input`) as HTMLInputElement;
		expect(box('[data-tool="core.ha.delegate"]').checked).toBe(false);
		expect(box('[data-tool="core.clock.time"]').checked).toBe(true);

		box('[data-skill="core.skill.clock"] [data-test="skill"]').click();
		await flushPromises();
		expect(box('[data-tool="core.clock.time"]').disabled).toBe(true);
		box('[data-tool="core.ha.delegate"]').click();
		await flushPromises();
		inDialog('[data-test="save"]').click();
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({
			permissions: {
				denied_skills: ["core.skill.clock", "skill.gone"],
				denied_tools: [],
			},
		});
	});

	it("exports a character's archive", async () => {
		const made = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:x");
		const clicked = vi
			.spyOn(HTMLAnchorElement.prototype, "click")
			.mockImplementation(() => undefined);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA, BRAVO] },
			"GET /voices": { status: 200, body: VOICES },
			"GET /characters/alpha/export": { status: 200, body: "PK" },
			"GET /characters/bravo/export": { status: 404 },
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		await wrapper
			.find('[data-character="alpha"] [data-test="export"]')
			.trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.path === "/characters/alpha/export")).toBe(true);
		expect(made).toHaveBeenCalledOnce();
		expect(clicked).toHaveBeenCalledOnce();
		await wrapper
			.find('[data-character="bravo"] [data-test="export"]')
			.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("HTTP 404");
	});

	it("imports a character, as new or in place of one", async () => {
		const SUMMARY = {
			character: {
				id: "alpha",
				name: "Alpha",
				language: "en",
				description: "Keeps the house.",
				voice: { name: "en_GB-x-low" },
				meta: {
					author: "A. Writer",
					url: "https://example.com/alpha",
					version: "1.2",
				},
				licence: "CC BY 4.0",
			},
			packs: ["en", "de"],
			portrait: true,
			portraits: ["idle", "smile"],
			problems: [],
			voice_offered: false,
			clash: "Alpha",
			copy_name: "Alpha 2",
		};
		let summary: unknown = SUMMARY;
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA] },
			"GET /voices": { status: 200, body: VOICES },
			"POST /character-imports/inspect": () => ({ status: 200, body: summary }),
			"POST /character-imports?mode=replace": { status: 200, body: ALPHA },
			"POST /character-imports?mode=new": {
				status: 422,
				body: {
					error: { code: "invalid_archive", message: "packs/en.json: bad" },
				},
			},
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		const pick = async () => {
			const input = wrapper.find<HTMLInputElement>('[data-test="import-file"]');
			Object.defineProperty(input.element, "files", {
				value: [new File(["PK"], "alpha.seneschal.zip")],
				configurable: true,
			});
			await input.trigger("change");
			await flushPromises();
		};
		await pick();
		const inspect = calls.find((c) => c.path === "/character-imports/inspect");
		expect(inspect?.headers["Content-Type"]).toBe("application/zip");
		const text = document.body.textContent ?? "";
		expect(text).toContain("Voice en_GB-x-low, language en.");
		expect(text).toContain("No speech server offers this voice yet.");
		expect(text).toContain("Response packs: en, de.");
		expect(text).toContain("With a portrait and expressions: Idle, [smile].");
		expect(inDialog('[data-test="import-credits"]').textContent?.trim()).toBe(
			"By A. Writer · version 1.2",
		);
		expect(inDialog('[data-test="import-url"]').textContent).toContain(
			"https://example.com/alpha",
		);
		expect(inDialog('[data-test="import-licence"]').textContent).toBe(
			"CC BY 4.0",
		);
		expect(text).toContain("There is already a character with this ID, Alpha.");
		inDialog('[data-test="import-new"]').click();
		await flushPromises();
		expect(document.body.textContent).toContain("packs/en.json: bad");
		inDialog('[data-test="import-replace"]').click();
		await flushPromises();
		expect(
			calls.some((c) => c.path === "/character-imports?mode=replace"),
		).toBe(true);
		expect(calls.filter((c) => c.path === "/characters").length).toBe(2);

		summary = {
			...SUMMARY,
			character: { ...SUMMARY.character, meta: {}, licence: "" },
			clash: null,
			packs: [],
			portraits: [],
			voice_offered: true,
			problems: ["packs/en.json: a brace"],
		};
		await pick();
		const after = document.body.textContent ?? "";
		expect(after).toContain("This archive cannot be imported:");
		expect(after).toContain("No response packs");
		expect(after).toContain("With a portrait.");
		expect(document.querySelector('[data-test="import-new"]')).toBeNull();
		expect(document.querySelector('[data-test="import-credits"]')).toBeNull();
		expect(document.querySelector('[data-test="import-licence"]')).toBeNull();
	});

	it("sets the credits and licence a character is shared with", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /characters": {
				status: 200,
				body: [
					{
						...ALPHA,
						character: { ...ALPHA.character, meta: { author: "Old" } },
					},
				],
			},
			"GET /voices": { status: 200, body: VOICES },
			"PUT /characters/alpha": { status: 200, body: ALPHA },
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		await wrapper.find('[data-test="edit"]').trigger("click");
		await flushPromises();
		inDialog('[data-test="sharing"] button').click();
		await flushPromises();
		await type(wrapper, "Author", "A. Writer");
		await type(wrapper, "Web page", "not a url");
		expect(document.body.textContent).toContain(
			"A web address starting with http:// or https://",
		);
		await type(wrapper, "Web page", "https://example.com/alpha");
		await type(wrapper, "Character version", "2");
		const licence = wrapper
			.findAllComponents({ name: "VTextarea" })
			.find((f) => f.props("label") === "Licence");
		licence?.vm.$emit("update:modelValue", "CC BY 4.0");
		await flushPromises();
		inDialog('[data-test="save"]').click();
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({
			meta: {
				author: "A. Writer",
				url: "https://example.com/alpha",
				version: "2",
			},
			licence: "CC BY 4.0",
		});
	});

	it("says when an archive cannot be read", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 200, body: [ALPHA] },
			"GET /voices": { status: 200, body: VOICES },
			"POST /character-imports/inspect": {
				status: 422,
				body: { error: { code: "invalid_archive", message: "Not a zip." } },
			},
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		const input = wrapper.find<HTMLInputElement>('[data-test="import-file"]');
		await input.trigger("change"); // nothing chosen: nothing happens
		Object.defineProperty(input.element, "files", {
			value: [new File(["x"], "x.zip")],
			configurable: true,
		});
		await wrapper.find('[data-test="import"]').trigger("click");
		await input.trigger("change");
		await flushPromises();
		expect(document.body.textContent).toContain("Not a zip.");
	});

	it("says when characters cannot be read", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /characters": { status: 503 },
			"GET /voices": { status: 200, body: VOICES },
		});
		const { wrapper } = await mountAt("/characters", CharactersView);
		expect(wrapper.text()).toContain("HTTP 503");
	});
});
