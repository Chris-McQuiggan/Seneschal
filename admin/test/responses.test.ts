import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect, VSwitch, VTextarea, VTextField } from "vuetify/components";
import type { CharacterOut, PacksOut } from "../src/api/types";
import { player } from "../src/media";
import { resetSession } from "../src/session";
import ResponsesView from "../src/views/ResponsesView.vue";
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
		voice: { name: "en_GB-a-medium", speaker: null, volume: 1 },
	},
	running: true,
	problem: null,
	ha_problems: [],
	renamed: false,
};

const EN = `{
	"_default": [
		{
			"say": "Done."
		}
	],
	"core.ha.error": [
		{
			"say": "Something went wrong."
		}
	],
	"own.key": [
		{
			"say": "Mine."
		}
	]
}
`;

const PACKS: PacksOut = {
	packs: [
		{ locale: "en", text: EN, problems: [] },
		{ locale: "fr", text: "{oops", problems: ["fr: not JSON"] },
	],
	outcomes: [
		{
			key: "core.clock.time",
			source: "skill_clock",
			description: "The time now",
			facts: {
				now: { type: "instant" },
				zone: { type: "text", optional: true, description: "Time zone" },
			},
		},
		{
			key: "core.ha.error",
			source: "skill_homeassistant",
			family: true,
			facts: {},
		},
		{
			key: "core.maths.result",
			source: "skill_maths",
			facts: {},
			plain: true,
		},
	],
	shipped: ["en", "de"],
};

type Wrapper = Awaited<ReturnType<typeof mountAt>>["wrapper"];

function field(wrapper: Wrapper, label: string, index = 0) {
	const found = wrapper
		.findAllComponents(VTextField)
		.filter((f) => f.props("label") === label)[index];
	if (!found) throw new Error(`no field ${label}`);
	return found;
}

async function type(wrapper: Wrapper, label: string, value: string, index = 0) {
	field(wrapper, label, index).vm.$emit("update:modelValue", value);
	await flushPromises();
}

async function click(wrapper: Wrapper, selector: string) {
	await wrapper.find(selector).trigger("click");
	await flushPromises();
}

function inDialog(selector: string) {
	const found = document.querySelector<HTMLElement>(
		`.v-overlay__content ${selector}`,
	);
	if (!found) throw new Error(`nothing matches ${selector}`);
	return found;
}

function core(extra: Record<string, Parameters<typeof fakeCore>[0][string]>) {
	return fakeCore({
		...SIGNED_IN,
		"GET /characters": { status: 200, body: [ALPHA] },
		"GET /characters/alpha/packs": { status: 200, body: PACKS },
		...extra,
	});
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	resetSession();
});

describe("the Responses page", () => {
	it("lists every outcome and what each one says", async () => {
		core({});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		expect(wrapper.text()).toContain("Alpha: responses");
		const key = (k: string) => wrapper.find(`[data-key="${k}"]`).text();
		expect(key("_default")).toContain("1 line");
		expect(key("core.clock.time")).toContain("No lines: uses _default");
		expect(key("core.maths.result")).toContain(
			"No lines: says Seneschal's plain line",
		);
		expect(key("core.ha.error")).toContain("core.ha.error.*");
		expect(key("own.key")).toContain("1 line");
		await type(wrapper, "Find an outcome", "time now");
		expect(
			wrapper.findAll("[data-key]").map((k) => k.attributes("data-key")),
		).toEqual(["core.clock.time"]);
		await click(wrapper, '[data-key="core.clock.time"]');
		expect(wrapper.text()).toContain("The time now");
		const facts = wrapper.find('[data-test="facts"]').text();
		expect(facts).toContain("{now} · instant");
		expect(facts).toContain("{zone} · text · may be missing");
		expect(wrapper.find('[data-test="no-lines"]').text()).toContain(
			"uses the lines of _default",
		);
	});

	it("words an outcome, previews each line and says it", async () => {
		const play = vi.spyOn(player, "play").mockResolvedValue(undefined);
		const calls = core({
			"POST /characters/alpha/packs/en/preview": {
				status: 200,
				body: {
					facts: {
						now: { type: "instant", epoch_ms: 0 },
						zone: { type: "text", value: "Europe/London" },
						lights: { type: "list", items: ["a", "b"] },
						room: { type: "room", area_id: "kitchen", name: "Kitchen" },
						day: { type: "date", iso: "2026-01-02" },
						wait: { type: "duration", ms: 90000 },
						weight: { type: "number", value: "2.5", unit: "kg" },
						none: undefined,
					},
					lines: [
						{
							group: 0,
							line: 0,
							source: "[smile] It is {now}.",
							text: "[smile] It is midnight.",
							spoken: "It is midnight.",
						},
						{
							group: 0,
							line: 1,
							source: "{nope}",
							reason: "needs nope",
						},
					],
				},
			},
			"POST /voices/preview": { status: 200, body: "RIFF" },
			"PUT /characters/alpha/packs/en": (call) => ({
				status: 200,
				body: {
					locale: "en",
					text: (call.body as { text: string }).text,
					problems: [],
				},
			}),
		});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await click(wrapper, '[data-key="core.clock.time"]');
		await click(wrapper, '[data-test="add-group"]');
		await type(wrapper, "Line 1", "[smile] It is {now}.");
		await click(wrapper, '[data-test="add-line"]');
		await type(wrapper, "Line 2", "{nope}");
		await type(wrapper, "When", "facts.now != none");
		await type(wrapper, "Weight", "2");
		expect(wrapper.find('[data-locale="en"]').text()).toContain("en •");
		expect(wrapper.find('[data-key="core.clock.time"]').text()).toContain(
			"2 lines",
		);

		await click(wrapper, '[data-test="preview"]');
		const preview = calls.filter((c) => c.path.endsWith("/preview")).at(-1);
		expect(preview?.body).toMatchObject({ key: "core.clock.time", facts: {} });
		const sent = JSON.parse((preview?.body as { text: string }).text) as Record<
			string,
			unknown
		>;
		expect(sent["core.clock.time"]).toEqual([
			{
				when: "facts.now != none",
				say: ["[smile] It is {now}.", "{nope}"],
				weight: 2,
			},
		]);
		const lines = wrapper.findAll('[data-test="line-preview"]');
		expect(lines[0]?.text()).toContain("[smile] It is midnight.");
		expect(lines[0]?.text()).toContain("spoken as: It is midnight.");
		expect(lines[1]?.text()).toContain("Not said: needs nope");
		const fact = (name: string) =>
			wrapper
				.findAllComponents(VTextField)
				.find((f) => String(f.props("label")).startsWith(`{${name}}`));
		expect(fact("zone")?.props("modelValue")).toBe("Europe/London");
		expect(fact("lights")?.props("modelValue")).toBe("a, b");
		expect(fact("room")?.props("modelValue")).toBe("Kitchen");
		expect(fact("day")?.props("type")).toBe("date");
		expect(fact("wait")?.props("modelValue")).toBe("90");
		expect(fact("weight")?.props("suffix")).toBe("kg");
		expect(fact("now")?.props("type")).toBe("datetime-local");

		await click(wrapper, '[data-test="play"]');
		expect(play).toHaveBeenCalledOnce();
		expect(calls.find((c) => c.path === "/voices/preview")?.body).toEqual({
			text: "It is midnight.",
			voice: ALPHA.character.voice,
			language: "en",
		});

		await click(wrapper, '[data-test="save"]');
		const put = calls.find((c) => c.method === "PUT");
		expect((put?.body as { text: string }).text).toContain('"core.clock.time"');
		expect(wrapper.text()).toContain("Saved.");
		expect(wrapper.find('[data-locale="en"]').text()).not.toContain("•");
	});

	it("previews with facts the administrator sets or leaves out", async () => {
		const calls = core({
			"POST /characters/alpha/packs/en/preview": (call) => {
				const facts = (call.body as { facts: Record<string, unknown> }).facts;
				const given: Record<string, unknown> = {
					now: { type: "instant", epoch_ms: 0 },
					zone: { type: "text", value: "Europe/London" },
				};
				for (const [name, fact] of Object.entries(facts)) {
					if (fact === null) delete given[name];
					else given[name] = fact;
				}
				return { status: 200, body: { facts: given, lines: [] } };
			},
		});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await click(wrapper, '[data-key="core.clock.time"]');
		await click(wrapper, '[data-test="add-group"]');
		await click(wrapper, '[data-test="preview"]');
		const settle = async () => {
			await new Promise((r) => setTimeout(r, 450));
			await flushPromises();
		};
		const previews = () =>
			calls.filter((c) => c.path.endsWith("/preview")).map((c) => c.body);

		await type(wrapper, "{zone} · text", "Asia/Tokyo");
		await settle();
		expect(previews().at(-1)).toMatchObject({
			facts: { zone: { type: "text", value: "Asia/Tokyo" } },
		});
		const zone = wrapper.find('[data-fact="zone"]');
		expect(zone.text()).toContain("Leave out (it may be missing)");
		await zone.find("input[type=checkbox]").setValue(true);
		await settle();
		expect(previews().at(-1)).toMatchObject({ facts: { zone: null } });
		expect(
			wrapper
				.findAllComponents(VTextField)
				.find((f) => f.props("label") === "{zone} · text")
				?.props("disabled"),
		).toBe(true);
		await wrapper
			.find('[data-fact="zone"] input[type=checkbox]')
			.setValue(false);
		await settle();
		expect(previews().at(-1)).toMatchObject({ facts: {} });

		// A value that is not a fact is shown as such and not sent.
		const sent = previews().length;
		await type(wrapper, "{now} · instant", "not a time");
		await settle();
		expect(wrapper.find('[data-fact="now"]').text()).toContain(
			"Not a valid instant.",
		);
		expect(previews().length).toBe(sent);
	});

	it("fetches real facts, names what a pack can use and points at typos", async () => {
		const writeText = vi.fn(() => Promise.resolve());
		Object.defineProperty(navigator, "clipboard", {
			value: { writeText },
			configurable: true,
		});
		const STATE = {
			key: "core.ha.state",
			source: "core.skill.homeassistant",
			facts: { entity: { type: "text" }, state: { type: "text" } },
			sources: [
				{
					tool: "core.ha.state",
					module: "core.skill.homeassistant",
					arguments: { entity_id: "string", note: "string?" },
				},
			],
		};
		let answer: { status: number; body: unknown } = {
			status: 200,
			body: {
				key: "core.ha.state",
				severity: "info",
				facts: {
					entity: { type: "text", value: "Front door" },
					state: { type: "text", value: "off" },
				},
			},
		};
		const calls = core({
			"GET /characters/alpha/packs": {
				status: 200,
				body: {
					...PACKS,
					outcomes: [
						...PACKS.outcomes,
						STATE,
						{
							key: "core.ha.done",
							source: "core.skill.homeassistant",
							facts: { ha_speech: { type: "text" } },
						},
					],
					packs: [
						{
							locale: "en",
							text: '{"core.ha.state": [{"when": "facts.stat == \'off\'", "say": "{entity} is {state}."}]}',
							problems: [],
						},
					],
				},
			},
			"POST /characters/alpha/packs/en/preview": (call) => ({
				status: 200,
				body: {
					timezone: "Europe/London",
					facts: (call.body as { facts: Record<string, unknown> }).facts,
					lines: [
						{
							group: 0,
							line: 0,
							source: "{entity} is {state}.",
							reason: "its condition does not hold",
							warnings: [
								"facts.stat: no fact stat (did you mean state?) here, so none",
							],
						},
					],
					references: [
						{
							kind: "line",
							text: "{entity}",
							value: "Front door",
							fact: "entity",
						},
						{
							kind: "condition",
							text: "facts.state",
							value: '"off"',
							fact: "state",
						},
						{ kind: "condition", text: "person", value: "none" },
					],
				},
			}),
			"POST /characters/alpha/packs/en/sample": () => answer,
		});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await click(wrapper, '[data-key="core.ha.state"]');
		expect(wrapper.find('[data-ref="{entity}"]').text()).toContain(
			"Front door",
		);
		expect(wrapper.find('[data-ref="facts.state"]').text()).toContain('"off"');
		expect(wrapper.find('[data-test="line-warning"]').text()).toContain(
			"did you mean state?",
		);
		await wrapper.find('[data-ref="facts.state"] button').trigger("click");
		expect(writeText).toHaveBeenCalledWith("facts.state");

		wrapper.findComponent(VSelect).vm.$emit("update:modelValue", 0);
		await flushPromises();
		expect(field(wrapper, "note (optional)").exists()).toBe(true);
		await type(wrapper, "entity_id", "binary_sensor.door");
		await click(wrapper, '[data-test="fetch"]');
		const sampleCall = calls.filter((c) => c.path.endsWith("/sample")).at(-1);
		expect(sampleCall?.body).toEqual({
			tool: "core.ha.state",
			arguments: { entity_id: "binary_sensor.door" },
		});
		const previews = () =>
			calls.filter((c) => c.path.endsWith("/preview")).map((c) => c.body);
		expect(previews().at(-1)).toMatchObject({
			facts: {
				entity: { type: "text", value: "Front door" },
				state: { type: "text", value: "off" },
			},
		});
		expect(wrapper.find('[data-test="fetched"]').text()).toContain(
			"Real facts from core.ha.state",
		);

		answer = {
			status: 200,
			body: {
				key: "core.ha.error.no_such_entity",
				severity: "error",
				facts: {},
			},
		};
		await click(wrapper, '[data-test="fetch"]');
		expect(wrapper.find('[data-test="fetched-other"]').text()).toContain(
			"The real answer was core.ha.error.no_such_entity, not core.ha.state",
		);
		expect(previews().at(-1)).toMatchObject({
			facts: { entity: null, state: null },
		});

		answer = {
			status: 504,
			body: { error: { code: "sample_failed", message: "No answer in time." } },
		};
		await click(wrapper, '[data-test="fetch"]');
		expect(wrapper.text()).toContain("No answer in time.");

		wrapper.findComponent(VSelect).vm.$emit("update:modelValue", -1);
		await flushPromises();
		expect(previews().at(-1)).toMatchObject({ facts: {} });
		expect(wrapper.find('[data-test="fetch"]').exists()).toBe(false);

		await click(wrapper, '[data-key="core.ha.done"]');
		expect(wrapper.find('[data-test="no-source"]').text()).toContain(
			"cannot be fetched without carrying it out",
		);
	});

	it("removes lines and groups, falling back again", async () => {
		const calls = core({
			"PUT /characters/alpha/packs/en": {
				status: 422,
				body: {
					error: {
						code: "invalid_pack",
						message: "en: first problem\nen: second problem",
					},
				},
			},
			"POST /characters/alpha/packs/en/preview": {
				status: 422,
				body: { error: { code: "invalid_pack", message: "bad pack" } },
			},
		});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await click(wrapper, '[data-key="own.key"]');
		expect(wrapper.text()).toContain("Only in this pack");
		await click(wrapper, '[data-test="add-line"]');
		await click(wrapper, '[data-test="remove-line"]');
		expect(wrapper.find('[data-key="own.key"]').text()).toContain("1 line");
		await click(wrapper, '[data-test="preview"]');
		expect(wrapper.find('[data-test="preview-error"]').text()).toContain(
			"bad pack",
		);
		await click(wrapper, '[data-test="remove-line"]');
		expect(wrapper.find('[data-key="own.key"]').exists()).toBe(false);
		await click(wrapper, '[data-key="core.ha.error"]');
		await click(wrapper, '[data-test="remove-group"]');
		expect(wrapper.find('[data-key="core.ha.error"]').text()).toContain(
			"uses _default",
		);
		await click(wrapper, '[data-test="save"]');
		const sent = JSON.parse(
			(calls.find((c) => c.method === "PUT")?.body as { text: string }).text,
		) as Record<string, unknown>;
		expect(Object.keys(sent)).toEqual(["_default"]);
		expect(wrapper.find('[data-test="save-error"]').text()).toContain(
			"second problem",
		);
	});

	it("edits a pack as JSON, and a pack that is not lines only as JSON", async () => {
		const calls = core({
			"PUT /characters/alpha/packs/fr": {
				status: 200,
				body: { locale: "fr", text: '{"_default": []}\n', problems: [] },
			},
		});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		const json = () => wrapper.findComponent(VSwitch);
		json().vm.$emit("update:modelValue", true);
		await flushPromises();
		const area = wrapper.findComponent(VTextarea);
		expect(area.props("modelValue")).toBe(EN);
		area.vm.$emit("update:modelValue", "{broken");
		await flushPromises();
		json().vm.$emit("update:modelValue", false);
		await flushPromises();
		expect(wrapper.text()).toContain("cannot be edited as lines");
		wrapper
			.findComponent(VTextarea)
			.vm.$emit("update:modelValue", '{"_default": [{"say": "Hi."}]}');
		await flushPromises();
		json().vm.$emit("update:modelValue", false);
		await flushPromises();
		expect(wrapper.find('[data-key="_default"]').text()).toContain("1 line");

		await click(wrapper, '[data-locale="fr"]');
		expect(wrapper.find('[data-test="problems"]').text()).toContain(
			"fr: not JSON",
		);
		expect(wrapper.findComponent(VTextarea).props("modelValue")).toBe("{oops");
		wrapper
			.findComponent(VTextarea)
			.vm.$emit("update:modelValue", '{"_default": []}');
		await flushPromises();
		await click(wrapper, '[data-test="save"]');
		expect(calls.find((c) => c.method === "PUT")?.path).toBe(
			"/characters/alpha/packs/fr",
		);
		expect(wrapper.find('[data-test="problems"]').exists()).toBe(false);
	});

	it("adds a language from Seneschal's own lines and deletes one", async () => {
		const calls = core({
			"GET /shipped-packs/de": {
				status: 200,
				body: {
					locale: "de",
					text: '{"_default": [{"say": "Erledigt."}]}\n',
					problems: [],
				},
			},
			"DELETE /characters/alpha/packs/fr": { status: 204 },
		});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await click(wrapper, '[data-test="add-locale"]');
		expect(wrapper.findComponent(VSelect).props("modelValue")).toBe("de");
		await type(wrapper, "Language", "fr");
		inDialog('[data-test="confirm-add"]').click();
		await flushPromises();
		expect(document.body.textContent).toContain("already has a pack for fr");
		await type(wrapper, "Language", "not a code");
		inDialog('[data-test="confirm-add"]').click();
		await flushPromises();
		expect(document.body.textContent).toContain("a code such as en");
		await type(wrapper, "Language", "");
		inDialog('[data-test="confirm-add"]').click();
		await flushPromises();
		expect(wrapper.find('[data-locale="de"]').text()).toContain("de •");
		expect(wrapper.find('[data-key="_default"]').text()).toContain("1 line");

		// A pack never saved goes without asking the core.
		await click(wrapper, '[data-test="delete-locale"]');
		inDialog('[data-test="confirm-delete"]').click();
		await flushPromises();
		expect(wrapper.find('[data-locale="de"]').exists()).toBe(false);

		await click(wrapper, '[data-locale="fr"]');
		await click(wrapper, '[data-test="delete-locale"]');
		inDialog('[data-test="confirm-delete"]').click();
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(wrapper.find('[data-locale="fr"]').exists()).toBe(false);
	});

	it("starts an empty pack in a new language", async () => {
		core({
			"GET /characters/alpha/packs": {
				status: 200,
				body: { ...PACKS, packs: [], shipped: [] },
			},
		});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		expect(wrapper.text()).toContain("has no response packs");
		await click(wrapper, '[data-test="add-locale"]');
		await type(wrapper, "Language", "en-GB");
		inDialog('[data-test="confirm-add"]').click();
		await flushPromises();
		expect(wrapper.find('[data-key="_default"]').text()).toContain(
			"plain line",
		);
	});

	it("asks before leaving with unsaved changes", async () => {
		core({ "GET /characters": { status: 200, body: [ALPHA] } });
		const confirm = vi.fn(() => false);
		vi.stubGlobal("confirm", confirm);
		const { wrapper, router } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await click(wrapper, '[data-test="add-group"]');
		await router.push("/characters");
		expect(confirm).toHaveBeenCalledOnce();
		expect(router.currentRoute.value.name).toBe("responses");
		const event = new Event("beforeunload", { cancelable: true });
		window.dispatchEvent(event);
		expect(event.defaultPrevented).toBe(true);
	});

	it("says when there is no such character", async () => {
		core({ "GET /characters": { status: 200, body: [] } });
		const { wrapper } = await mountAt(
			"/characters/nobody/responses",
			ResponsesView,
		);
		expect(wrapper.text()).toContain("There is no such character.");
	});

	it("says when the packs cannot be read", async () => {
		core({ "GET /characters/alpha/packs": { status: 503 } });
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		expect(wrapper.text()).toContain("HTTP 503");
	});

	it("does not call a pack laid out another way changed", async () => {
		const text = '{"_default": [{"say": ["Done."], "weight": 1}]}';
		core({
			"GET /characters/alpha/packs": {
				status: 200,
				body: { ...PACKS, packs: [{ locale: "en", text, problems: [] }] },
			},
		});
		const confirm = vi.fn(() => false);
		vi.stubGlobal("confirm", confirm);
		const { router } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await router.push("/characters");
		expect(confirm).not.toHaveBeenCalled();
	});

	it("shows the preview last asked for, however late an earlier one is", async () => {
		core({});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		const answers: Record<string, (error: string) => void> = {};
		vi.stubGlobal(
			"fetch",
			vi.fn(
				(_url: string, init: RequestInit) =>
					new Promise<Response>((resolve) => {
						const { key } = JSON.parse(String(init.body)) as { key: string };
						answers[key] = (message) =>
							resolve(
								new Response(
									JSON.stringify({ error: { code: "x", message } }),
									{
										status: 422,
									},
								),
							);
					}),
			),
		);
		await click(wrapper, '[data-key="core.ha.error"]');
		await click(wrapper, '[data-key="own.key"]');
		answers["own.key"]!("about own.key");
		await flushPromises();
		answers["core.ha.error"]!("about core.ha.error");
		await flushPromises();
		expect(wrapper.text()).toContain("about own.key");
		expect(wrapper.text()).not.toContain("about core.ha.error");
	});

	it("keeps what is typed while a pack is being saved", async () => {
		let save: () => void = () => undefined;
		core({});
		const { wrapper } = await mountAt(
			"/characters/alpha/responses",
			ResponsesView,
		);
		await click(wrapper, '[data-test="add-group"]');
		const before = wrapper.findAll("textarea, input").length;
		vi.stubGlobal(
			"fetch",
			vi.fn((_url: string, init: RequestInit) => {
				const { text } = JSON.parse(String(init.body)) as { text: string };
				const body = JSON.stringify({ locale: "en", text, problems: [] });
				return new Promise<Response>((resolve) => {
					save = () => resolve(new Response(body, { status: 200 }));
				});
			}),
		);
		await click(wrapper, '[data-test="save"]');
		const finish = save;
		await click(wrapper, '[data-test="add-group"]');
		const during = wrapper.findAll("textarea, input").length;
		expect(during).toBeGreaterThan(before);
		finish();
		await flushPromises();
		expect(wrapper.findAll("textarea, input")).toHaveLength(during);
	});
});
