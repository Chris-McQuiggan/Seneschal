import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ModuleOut } from "../src/api/types";
import ModulesView from "../src/views/ModulesView.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

function module(id: string, over: Partial<ModuleOut> = {}): ModuleOut {
	return {
		id,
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
		tools: [{ id: "core.maths.calculate", description: "Sums" }],
		runtime_tools: false,
		...over,
	};
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Modules page", () => {
	it("lists modules with what their manifests declare", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /modules": {
				status: 200,
				body: [
					module("core.tts.wyoming", {
						kinds: ["tts"],
						tools: [],
						network: ["{setting: servers}"],
						ha_actions: ["tts.clear_cache"],
						health: { state: "down", reason: "no server answers" },
					}),
					module("core.skill.maths"),
				],
			},
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		const cards = wrapper.findAll('[data-test="module"]');
		expect(cards.map((c) => c.attributes("data-module"))).toEqual([
			"core.skill.maths",
			"core.tts.wyoming",
		]);
		expect(cards[0]?.text()).toContain("core.maths.calculate");
		expect(cards[1]?.text()).toContain("{setting: servers}");
		expect(cards[1]?.text()).toContain("tts.clear_cache");
		expect(cards[1]?.text()).toContain("no server answers");
	});

	it("switches a module off after asking, and says what replaces it", async () => {
		const confirm = vi.fn(() => true);
		vi.stubGlobal("confirm", confirm);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /modules": {
				status: 200,
				body: [module("core.tts.wyoming", { kinds: ["tts"] })],
			},
			"PUT /modules/core.tts.wyoming/enabled": {
				status: 200,
				body: module("core.tts.wyoming", {
					kinds: ["tts"],
					enabled: false,
					running: false,
					health: null,
				}),
			},
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		await wrapper.find('[data-test="enabled"] input').setValue(false);
		await flushPromises();
		expect(confirm).toHaveBeenCalledWith(
			expect.stringContaining("replies show as text"),
		);
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toEqual({ enabled: false });
		const card = wrapper.find('[data-test="module"]');
		expect(card.text()).toContain("Off");
		expect(card.find('[data-test="fallback"]').text()).toContain(
			"replies show as text",
		);
	});

	it("says that nothing stands in for the Home Assistant skill", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /modules": {
				status: 200,
				body: [
					module("core.skill.homeassistant", { enabled: false, health: null }),
					module("core.skill.maths", { enabled: false, health: null }),
				],
			},
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		const [delegate, maths] = wrapper.findAll('[data-test="fallback"]');
		expect(delegate?.text()).toContain("Home Assistant is unavailable");
		expect(maths?.text()).toContain("go to Home Assistant's agent");
	});

	it("keeps a module on when the question is declined", async () => {
		vi.stubGlobal("confirm", () => false);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /modules": { status: 200, body: [module("core.skill.maths")] },
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		await wrapper.find('[data-test="enabled"] input').setValue(false);
		await flushPromises();
		expect(calls.some((c) => c.method === "PUT")).toBe(false);
	});

	it("switches a module on without asking, and restarts one that failed", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /modules": {
				status: 200,
				body: [
					module("core.skill.maths", {
						enabled: false,
						running: false,
						health: null,
					}),
					module("core.skill.clock", {
						running: false,
						restartable: true,
						health: { state: "down", reason: "failed to start: boom" },
					}),
				],
			},
			"PUT /modules/core.skill.maths/enabled": {
				status: 200,
				body: module("core.skill.maths"),
			},
			"POST /modules/core.skill.clock/restart": { status: 200, body: {} },
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		const maths = wrapper.find('[data-module="core.skill.maths"]');
		await maths.find('[data-test="enabled"] input').setValue(true);
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
			enabled: true,
		});
		await wrapper.find('[data-test="restart"]').trigger("click");
		await flushPromises();
		expect(
			calls.some((c) => c.path === "/modules/core.skill.clock/restart"),
		).toBe(true);
	});

	it("shows an error the Admin API gives", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /modules": {
				status: 500,
				body: { error: { code: "x", message: "It broke." } },
			},
		});
		const { wrapper } = await mountAt("/modules", ModulesView);
		expect(wrapper.text()).toContain("It broke.");
	});
});
