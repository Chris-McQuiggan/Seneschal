import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect, VSwitch } from "vuetify/components";
import type { ModuleOut } from "../src/api/types";
import { guardedAllowed } from "../src/controlPatterns";
import { DraftError, fieldsOf, fromDraft, toDraft } from "../src/schemaForm";
import ModulesView from "../src/views/ModulesView.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const SCHEMA = {
	properties: {
		servers: { type: "array", items: { type: "string" }, title: "Servers" },
		language: {
			anyOf: [{ type: "string" }, { type: "null" }],
			title: "Language",
		},
		connect_timeout_ms: { type: "integer", minimum: 50, title: "Connect" },
		ratio: { type: "number", maximum: 1, title: "Ratio" },
		delegate: { type: "boolean", title: "Delegate" },
		system: {
			anyOf: [{ type: "string", enum: ["uk", "us"] }, { type: "null" }],
			title: "System",
		},
		offsets: {
			type: "object",
			additionalProperties: { type: "integer" },
			title: "Offsets",
		},
		pairs: { type: "array", items: { type: "integer" }, title: "Pairs" },
		odd: true,
	},
};

const GUARDED = ["*", "!lock.*", "!cover.*"];

describe("control patterns that allow what is denied by default", () => {
	it.each([
		[GUARDED, []],
		[[], []],
		[["*"], ["lock", "cover"]],
		[["light.*", "switch.fan"], []],
		[["lock.front_door"], ["lock"]],
		[["lock.*", "!lock.*"], []],
		[["*", "!lock.front_door", "!cover.*"], ["lock"]],
		[["*", "!*"], []],
		[["l*.hall"], ["lock"]],
	])("%j allows %j", (patterns, domains) => {
		expect(guardedAllowed(GUARDED, patterns)).toEqual(domains);
	});
});

describe("fields from a JSON Schema", () => {
	it("gives each property an input of its kind", () => {
		const fields = fieldsOf(SCHEMA);
		expect(fields.map((f) => [f.name, f.kind, f.nullable])).toEqual([
			["servers", "lines", false],
			["language", "text", true],
			["connect_timeout_ms", "integer", false],
			["ratio", "number", false],
			["delegate", "boolean", false],
			["system", "choice", true],
			["offsets", "json", false],
			["pairs", "json", false],
		]);
		expect(fields[2]?.minimum).toBe(50);
		expect(fields[3]?.maximum).toBe(1);
		expect(fields[5]?.choices).toEqual(["uk", "us"]);
		expect(fieldsOf({})).toEqual([]);
	});

	it("turns values into drafts and back", () => {
		const [servers, language, timeout, , delegate, system, offsets] =
			fieldsOf(SCHEMA);
		if (!servers || !language || !timeout || !delegate || !system || !offsets)
			throw new Error("fields missing");
		expect(toDraft(servers, ["tcp://a:1", "tcp://b:2"])).toBe(
			"tcp://a:1\ntcp://b:2",
		);
		expect(fromDraft(servers, " tcp://a:1\n\n tcp://b:2 ")).toEqual([
			"tcp://a:1",
			"tcp://b:2",
		]);
		expect(toDraft(servers, undefined)).toBe("");
		expect(toDraft(language, null)).toBe("");
		expect(fromDraft(language, " ")).toBeNull();
		expect(fromDraft(language, "en")).toBe("en");
		expect(toDraft(timeout, 1000)).toBe("1000");
		expect(fromDraft(timeout, "250")).toBe(250);
		expect(fromDraft(timeout, "soon")).toBe("soon");
		expect(toDraft(delegate, true)).toBe(true);
		expect(fromDraft(delegate, false)).toBe(false);
		expect(fromDraft(system, "")).toBeNull();
		expect(toDraft(offsets, { hall: 100 })).toContain('"hall": 100');
		expect(fromDraft(offsets, '{"hall": 50}')).toEqual({ hall: 50 });
		expect(() => fromDraft(offsets, "{")).toThrow(DraftError);
	});
});

function module(id: string): ModuleOut {
	return {
		id,
		version: "0.0.0",
		kinds: ["stt"],
		enabled: true,
		running: true,
		health: { state: "ok", reason: "" },
		restartable: false,
		isolation: "in_process",
		resources: "negligible",
		locales: ["*"],
		network: [],
		ha_domains: [],
		ha_actions: [],
		ha_commands: [],
		secrets: [],
		tools: [],
		runtime_tools: false,
	};
}

const STT_SCHEMA = {
	properties: {
		hosts: { type: "array", items: { type: "string" }, title: "Hosts" },
		connect_timeout_ms: { type: "integer", minimum: 50, title: "Connect" },
		offsets: { type: "object", title: "Offsets" },
	},
};

function settings(
	value: Record<string, unknown>,
	now: Partial<ModuleOut> = {},
): unknown {
	return {
		value,
		json_schema: STT_SCHEMA,
		module: { ...module("core.stt.wyoming"), ...now },
	};
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

async function openSettings(answers: Record<string, unknown>) {
	const calls = fakeCore({
		...SIGNED_IN,
		"GET /modules": { status: 200, body: [module("core.stt.wyoming")] },
		"GET /modules/core.stt.wyoming/settings": {
			status: 200,
			body: settings({
				hosts: ["tcp://stt.example:10300"],
				connect_timeout_ms: 1000,
				offsets: {},
			}),
		},
		...(answers as Record<string, never>),
	});
	const { wrapper } = await mountAt("/modules", ModulesView);
	await wrapper.find('[data-test="toggle-settings"]').trigger("click");
	await flushPromises();
	return { calls, wrapper };
}

describe("a module's settings on the Modules page", () => {
	it("labels fields from the messages and saves them", async () => {
		const { calls, wrapper } = await openSettings({
			"PUT /modules/core.stt.wyoming/settings": {
				status: 200,
				body: settings({
					hosts: ["tcp://a.example:1", "tcp://b.example:2"],
					connect_timeout_ms: 500,
					offsets: {},
				}),
			},
		});
		const form = wrapper.find('[data-test="settings-form"]');
		expect(form.text()).toContain("Connect timeout (ms)");
		await form
			.find('[data-field="hosts"] textarea')
			.setValue("tcp://a.example:1\ntcp://b.example:2");
		await form.find('[data-field="connect_timeout_ms"] input').setValue("500");
		await form.find("form").trigger("submit");
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toEqual({
			value: {
				hosts: ["tcp://a.example:1", "tcp://b.example:2"],
				connect_timeout_ms: 500,
				offsets: {},
			},
		});
		expect(form.find('[data-test="saved"]').text()).toContain("is running");
	});

	it.each([
		[{ enabled: false, running: false, health: null }, "switched on"],
		[{ running: false, restartable: true }, "did not start"],
	])("says what saving did to a module that is %o", async (now, said) => {
		const { wrapper } = await openSettings({
			"PUT /modules/core.stt.wyoming/settings": {
				status: 200,
				body: settings({ hosts: [], connect_timeout_ms: 500 }, now),
			},
		});
		await wrapper.find('[data-test="settings-form"] form').trigger("submit");
		await flushPromises();
		expect(wrapper.find('[data-test="saved"]').text()).toContain(said);
	});

	it("shows each problem the core finds beside its field", async () => {
		const { wrapper } = await openSettings({
			"PUT /modules/core.stt.wyoming/settings": {
				status: 422,
				body: {
					error: {
						code: "invalid_settings",
						message: "These settings have problems.",
						problems: [
							{
								path: "connect_timeout_ms",
								message: "Input should be greater than or equal to 50",
							},
						],
					},
				},
			},
		});
		const form = wrapper.find('[data-test="settings-form"]');
		await form.find('[data-field="connect_timeout_ms"] input').setValue("1");
		await form.find("form").trigger("submit");
		await flushPromises();
		expect(form.find('[data-field="connect_timeout_ms"]').text()).toContain(
			"greater than or equal to 50",
		);
		expect(form.text()).toContain("These settings have problems.");
	});

	it("refuses JSON it cannot read without asking the core", async () => {
		const { calls, wrapper } = await openSettings({});
		const form = wrapper.find('[data-test="settings-form"]');
		await form.find('[data-field="offsets"] textarea').setValue("{");
		await form.find("form").trigger("submit");
		await flushPromises();
		expect(calls.some((c) => c.method === "PUT")).toBe(false);
		expect(form.find('[data-field="offsets"]').text()).toContain(
			"not valid JSON",
		);
	});

	it("links to the page that edits a setting instead of repeating it", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /modules": { status: 200, body: [module("core.skill.timers")] },
			"GET /modules/core.skill.timers/settings": {
				status: 200,
				body: {
					value: { room_timer_satellite: { kitchen: "one" } },
					json_schema: {
						properties: { room_timer_satellite: { type: "object" } },
					},
					module: module("core.skill.timers"),
				},
			},
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		await wrapper.find('[data-test="toggle-settings"]').trigger("click");
		await flushPromises();
		const link = wrapper.find('[data-test="elsewhere"] a');
		expect(link.attributes("href")).toBe("/devices");
		expect(link.text()).toBe("set on the Devices page");
		expect(wrapper.find('[data-test="settings-form"] form').exists()).toBe(
			false,
		);
	});

	it("keeps what another page saved while the form was open", async () => {
		let servers = ["tcp://old.example:1"];
		const body = () => ({
			value: { servers, connect_timeout_ms: 1000 },
			json_schema: {
				properties: {
					servers: { type: "array", items: { type: "string" } },
					connect_timeout_ms: { type: "integer" },
				},
			},
			module: module("core.stt.wyoming"),
		});
		const { calls, wrapper } = await openSettings({
			"GET /modules/core.stt.wyoming/settings": () => ({
				status: 200,
				body: body(),
			}),
			"PUT /modules/core.stt.wyoming/settings": () => ({
				status: 200,
				body: body(),
			}),
		});
		expect(wrapper.find('[data-test="elsewhere"] a').attributes("href")).toBe(
			"/speech",
		);
		servers = ["tcp://new.example:1"];
		await wrapper.find('[data-test="settings-form"] form').trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
			value: { servers: ["tcp://new.example:1"], connect_timeout_ms: 1000 },
		});
	});

	it.each([
		[
			{ status: 200, body: [{ value: "todo.food", name: "Food" }] },
			[
				["Default", ""],
				["Food", "todo.food"],
				["todo.gone", "todo.gone"],
			],
		],
		[
			{ status: 409, body: { error: { code: "no_choices", message: "" } } },
			[
				["Default", ""],
				["todo.gone", "todo.gone"],
			],
		],
	])(
		"offers what the module says a setting may be: %o",
		async (answer, items) => {
			const stored = {
				value: { shopping_list: "todo.gone" },
				json_schema: {
					properties: {
						shopping_list: {
							anyOf: [{ type: "string" }, { type: "null" }],
							format: "module-choice",
						},
					},
				},
				module: module("core.skill.mealie"),
			};
			const calls = fakeCore({
				...SIGNED_IN,
				"GET /modules": { status: 200, body: [module("core.skill.mealie")] },
				"GET /modules/core.skill.mealie/settings": {
					status: 200,
					body: stored,
				},
				"GET /modules/core.skill.mealie/settings/shopping_list/choices": answer,
				"PUT /modules/core.skill.mealie/settings": {
					status: 200,
					body: stored,
				},
			});
			const { wrapper } = await mountAt("/modules", ModulesView);
			await wrapper.find('[data-test="toggle-settings"]').trigger("click");
			await flushPromises();
			const select = wrapper.findComponent(VSelect);
			expect(select.props("label")).toContain("Shopping list");
			expect(
				(select.props("items") as { title: string; value: string }[]).map(
					(i) => [i.title, i.value],
				),
			).toEqual(items);
			select.vm.$emit("update:modelValue", "");
			await wrapper.find('[data-test="settings-form"] form').trigger("submit");
			await flushPromises();
			expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
				value: { shopping_list: null },
			});
		},
	);

	const LISTS = "/modules/core.skill.lists/settings";
	const person = (id: string, name: string) => ({ person: { id, name } });

	/** The settings of the lists, where people have some of their own. */
	async function openLists(of_people: Record<string, string>, people: unknown) {
		const stored = {
			value: { of_people },
			json_schema: {
				properties: {
					of_people: { type: "object", format: "module-choice-per-person" },
				},
			},
			module: module("core.skill.lists"),
		};
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /modules": { status: 200, body: [module("core.skill.lists")] },
			[`GET ${LISTS}`]: { status: 200, body: stored },
			[`GET ${LISTS}/of_people/choices`]: {
				status: 200,
				body: [
					{ value: "todo.sam", name: "Sam's jobs" },
					{ value: "todo.alex", name: "Alex's jobs" },
				],
			},
			[`PUT ${LISTS}`]: { status: 200, body: stored },
			...(people ? { "GET /people": { status: 200, body: { people } } } : {}),
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		await wrapper.find('[data-test="toggle-settings"]').trigger("click");
		await flushPromises();
		const save = async () => {
			await wrapper.find('[data-test="settings-form"] form').trigger("submit");
			await flushPromises();
			return calls.findLast((c) => c.method === "PUT")?.body;
		};
		const selects = () => wrapper.findAllComponents(VSelect);
		return { wrapper, selects, save };
	}

	it("offers the choices for each person", async () => {
		const { selects, save } = await openLists({ p1: "todo.sam" }, [
			person("p1", "Sam"),
			person("p2", "Alex"),
		]);
		expect(
			selects().map((s) => [s.props("label"), s.props("modelValue")]),
		).toEqual([
			["Sam", "todo.sam"],
			["Alex", ""],
		]);
		expect(selects()[1]?.props("items")).toEqual([
			{ title: "None", value: "" },
			{ title: "Sam's jobs", value: "todo.sam" },
			{ title: "Alex's jobs", value: "todo.alex" },
		]);
		selects()[1]?.vm.$emit("update:modelValue", "todo.alex");
		await flushPromises();
		selects()[0]?.vm.$emit("update:modelValue", "");
		expect(await save()).toEqual({
			value: { of_people: { p2: "todo.alex" } },
		});
	});

	it("keeps what belongs to somebody who was removed, until it is cleared", async () => {
		const { selects, save } = await openLists({ gone: "todo.old" }, [
			person("p1", "Sam"),
		]);
		const last = selects()[1];
		expect(last?.props("label")).toBe("Someone who was removed");
		expect(last?.props("items")).toContainEqual({
			title: "todo.old",
			value: "todo.old",
		});
		expect(await save()).toEqual({
			value: { of_people: { gone: "todo.old" } },
		});
		last?.vm.$emit("update:modelValue", "");
		expect(await save()).toEqual({ value: { of_people: {} } });
	});

	it("says where people are added, and when they cannot be read", async () => {
		const nobody = await openLists({}, []);
		expect(nobody.wrapper.text()).toContain("Add people on the People page");
		const unread = await openLists({ p1: "todo.sam" }, null);
		expect(unread.wrapper.text()).toContain("People cannot be read just now.");
		expect(unread.selects()).toEqual([]);
		expect(await unread.save()).toEqual({
			value: { of_people: { p1: "todo.sam" } },
		});
	});

	const CALENDAR = "/modules/core.skill.calendar/settings";

	/** The settings of the calendars, two of which are there. */
	async function openCalendars(calendars: object, people: unknown) {
		const stored = {
			value: { calendars },
			json_schema: {
				properties: {
					calendars: { type: "object", format: "module-choices-of-people" },
				},
			},
			module: module("core.skill.calendar"),
		};
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /modules": { status: 200, body: [module("core.skill.calendar")] },
			[`GET ${CALENDAR}`]: { status: 200, body: stored },
			[`GET ${CALENDAR}/calendars/choices`]: {
				status: 200,
				body: [
					{ value: "calendar.family", name: "Family" },
					{ value: "calendar.sam", name: "Sam" },
				],
			},
			[`PUT ${CALENDAR}`]: { status: 200, body: stored },
			...(people ? { "GET /people": { status: 200, body: { people } } } : {}),
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		await wrapper.find('[data-test="toggle-settings"]').trigger("click");
		await flushPromises();
		const save = async () => {
			await wrapper.find('[data-test="settings-form"] form').trigger("submit");
			await flushPromises();
			return calls.findLast((c) => c.method === "PUT")?.body;
		};
		const selects = () => wrapper.findAllComponents(VSelect);
		const switches = () =>
			wrapper
				.findAllComponents(VSwitch)
				.filter((s) => s.props("label") === "Private");
		return { wrapper, selects, switches, save };
	}

	it("says whom each calendar is for, and which are private", async () => {
		const { selects, switches, save } = await openCalendars({}, [
			person("p1", "Sam"),
		]);
		expect(
			selects().map((s) => [s.props("label"), s.props("modelValue")]),
		).toEqual([
			["Family", ""],
			["Sam", ""],
		]);
		expect(selects()[0]?.props("items")).toEqual([
			{ title: "Not used", value: "" },
			{ title: "Everyone", value: "*" },
			{ title: "Sam", value: "p1" },
		]);
		selects()[0]?.vm.$emit("update:modelValue", "*");
		await flushPromises();
		expect(switches()).toHaveLength(0);
		selects()[1]?.vm.$emit("update:modelValue", "p1");
		await flushPromises();
		switches()[0]?.vm.$emit("update:modelValue", true);
		await flushPromises();
		expect(await save()).toEqual({
			value: {
				calendars: {
					"calendar.family": { person: null, private: false },
					"calendar.sam": { person: "p1", private: true },
				},
			},
		});
		selects()[1]?.vm.$emit("update:modelValue", "*");
		await flushPromises();
		selects()[0]?.vm.$emit("update:modelValue", "");
		await flushPromises();
		expect(await save()).toEqual({
			value: {
				calendars: { "calendar.sam": { person: null, private: false } },
			},
		});
	});

	it.each([
		["was removed", [], "Someone who was removed"],
		["cannot be read", null, "One person (people cannot be read just now)"],
	])(
		"keeps a private calendar private when its person %s",
		async (_why, people, title) => {
			const calendars = { "calendar.old": { person: "gone", private: true } };
			const { selects, save } = await openCalendars(calendars, people);
			const last = selects()[2];
			expect(last?.props("label")).toBe("calendar.old");
			expect(last?.props("items")).toContainEqual({ title, value: "gone" });
			expect(await save()).toEqual({ value: { calendars } });
		},
	);

	it("warns while the patterns allow what is denied by default", async () => {
		const { wrapper } = await openSettings({
			"GET /modules/core.stt.wyoming/settings": {
				status: 200,
				body: {
					value: { control: GUARDED },
					json_schema: {
						properties: {
							control: {
								type: "array",
								items: { type: "string" },
								format: "control-patterns",
								default: GUARDED,
							},
						},
					},
					module: module("core.stt.wyoming"),
				},
			},
		});
		const warning = () => wrapper.find('[data-test="field-warning"]');
		expect(warning().exists()).toBe(false);
		const list = wrapper.find('[data-field="control"] textarea');
		await list.setValue("*\n!cover.*");
		expect(warning().text()).toContain("can control: locks.");
		await list.setValue("");
		expect(warning().exists()).toBe(false);
	});

	it("says when a module has no settings", async () => {
		const { wrapper } = await openSettings({
			"GET /modules/core.stt.wyoming/settings": {
				status: 200,
				body: {
					value: {},
					json_schema: {},
					module: module("core.stt.wyoming"),
				},
			},
		});
		expect(wrapper.text()).toContain("This module has no settings.");
		await wrapper.find('[data-test="toggle-settings"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-test="settings-form"]').exists()).toBe(false);
	});
});
