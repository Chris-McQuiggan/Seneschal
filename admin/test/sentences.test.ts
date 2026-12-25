import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ModuleOut, SentencesOut } from "../src/api/types";
import ModulesView from "../src/views/ModulesView.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const CLOCK: ModuleOut = {
	id: "skill.clock",
	version: "0.0.0",
	kinds: ["skill"],
	enabled: true,
	running: true,
	health: { state: "ok", reason: "" },
	restartable: false,
	isolation: "in_process",
	resources: "negligible",
	locales: ["en"],
	network: [],
	ha_domains: [],
	ha_actions: [],
	ha_commands: [],
	secrets: [],
	tools: [{ id: "clock.time", description: "The time" }],
	runtime_tools: false,
};

function sentences(over: Partial<SentencesOut> = {}): SentencesOut {
	return {
		tools: [
			{
				tool: "clock.time",
				module: "skill.clock",
				description: "The time",
				matched: true,
				groups: [
					{
						locale: "en",
						origin: "module",
						source: "skill.clock",
						sentences: ["what time is it [now]"],
					},
					{
						locale: "en",
						origin: "own",
						source: "custom panel",
						sentences: ["how late is it"],
					},
				],
			},
		],
		locales: ["en"],
		problems: [],
		...over,
	};
}

function core(over: Parameters<typeof fakeCore>[0] = {}) {
	return fakeCore({
		"GET /setup": { status: 200, body: { needs_account: false } },
		"GET /session": { status: 200, body: SESSION },
		"GET /modules": { status: 200, body: [CLOCK] },
		"GET /sentences": { status: 200, body: sentences() },
		...over,
	});
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("sentences on the Modules page", () => {
	it("shows a tool's sentences and saves the administrator's own", async () => {
		const changed = sentences();
		changed.tools[0]!.groups[1]!.sentences = ["how late is it", "got the time"];
		const calls = core({
			"PUT /sentences/clock.time/en": { status: 200, body: changed },
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		await wrapper.get('[data-test="toggle-sentences"]').trigger("click");
		const tool = wrapper.get('[data-test="tool-sentences"]');
		expect(tool.text()).toContain("what time is it [now]");
		expect(tool.text()).toContain("(this|that)");
		expect(tool.text()).toContain("{area:room}");
		const own = tool.get('[data-test="own"] textarea');
		expect((own.element as HTMLTextAreaElement).value).toBe("how late is it");
		const save = tool.get('[data-test="save-sentences"]');
		expect(save.attributes("disabled")).toBeDefined();
		await own.setValue("how late is it\n\ngot the time");
		await save.trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({
			sentences: ["how late is it", "got the time"],
		});
		expect(tool.get('[role="status"]').text()).toContain("Saved");
	});

	it("keeps what was typed when it is refused, and says why", async () => {
		core({
			"PUT /sentences/clock.time/en": {
				status: 422,
				body: {
					error: { code: "invalid_sentence", message: "There is no <x>." },
				},
			},
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		await wrapper.get('[data-test="toggle-sentences"]').trigger("click");
		const own = wrapper.get('[data-test="own"] textarea');
		await own.setValue("time <x>");
		await wrapper.get('[data-test="save-sentences"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("There is no <x>.");
		expect((own.element as HTMLTextAreaElement).value).toBe("time <x>");
	});

	it("tries a sentence", async () => {
		let matches = [
			{ tool: "timers.start", arguments: { minutes: 10 } },
			{ tool: "clock.time", arguments: {} },
		];
		core({
			"POST /sentences/try": () => ({
				status: 200,
				body: { person: "Sam", matches },
			}),
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		const card = wrapper.get('[data-test="try"]');
		await card.get("input").setValue("it's Sam, ten minutes");
		await card.get("form").trigger("submit");
		await flushPromises();
		const result = card.get('[data-test="try-result"]').text();
		expect(result).toContain("Sam is taken to be speaking.");
		expect(result).toContain("This runs timers.start.");
		expect(result).toContain("minutes: 10");
		expect(result).toContain("less well: clock.time");
		matches = [];
		await card.get("form").trigger("submit");
		await flushPromises();
		expect(card.text()).toContain("goes to Home Assistant");
	});

	it("reports problems, and removes sentences for a tool that is not running", async () => {
		const orphan = sentences({ problems: ["en: a clash"] });
		orphan.tools[0]!.module = null;
		orphan.tools[0]!.groups = orphan.tools[0]!.groups.slice(1);
		const calls = core({
			"GET /sentences": { status: 200, body: orphan },
			"PUT /sentences/clock.time/en": {
				status: 200,
				body: sentences({ tools: [] }),
			},
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		expect(wrapper.get('[data-test="sentence-problems"]').text()).toContain(
			"en: a clash",
		);
		await wrapper.get('[data-test="remove-orphan"]').trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ sentences: [] });
		expect(wrapper.find('[data-test="orphans"]').exists()).toBe(false);
	});

	it("leaves sentences out while nothing matches them", async () => {
		core({ "GET /sentences": { status: 409, body: { error: {} } } });
		const { wrapper } = await mountAt("/modules", ModulesView);
		expect(wrapper.find('[data-test="try"]').exists()).toBe(false);
		expect(wrapper.find('[data-test="toggle-sentences"]').exists()).toBe(false);
		expect(wrapper.findAll('[data-test="module"]')).toHaveLength(1);
	});
});
