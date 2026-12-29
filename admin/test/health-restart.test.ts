import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import HealthView from "../src/views/HealthView.vue";
import { restartCore } from "../src/restart";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

vi.mock("../src/restart", () => ({ restartCore: vi.fn(async () => true) }));

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

function summary(broken: boolean): unknown {
	return {
		status: broken ? "down" : "ok",
		version: "0.0.0",
		components: {
			"core.skill.maths": broken
				? { state: "down", reason: "failed to start: boom" }
				: { state: "ok", reason: "" },
			"core.stt.wyoming": { state: "down", reason: "no server answers" },
		},
		notices: [],
		restartable: broken ? ["core.skill.maths"] : [],
	};
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
	vi.mocked(restartCore).mockClear();
});

describe("restarting from the Health page", () => {
	it("offers a restart only for a module that failed to start", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /health": { status: 200, body: summary(true) },
			"POST /modules/core.skill.maths/restart": {
				status: 200,
				body: summary(false),
			},
		});
		const { wrapper } = await mountAt("/", HealthView);
		const rows = wrapper.findAll("tbody tr");
		const maths = rows.find((r) => r.text().includes("core.skill.maths"));
		const stt = rows.find((r) => r.text().includes("core.stt.wyoming"));
		expect(stt?.find('[data-test="restart-module"]').exists()).toBe(false);
		await maths?.find('[data-test="restart-module"]').trigger("click");
		await flushPromises();
		expect(
			calls.some((c) => c.path === "/modules/core.skill.maths/restart"),
		).toBe(true);
		expect(restartCore).not.toHaveBeenCalled();
		expect(wrapper.find('[data-test="restart-module"]').exists()).toBe(false);
		wrapper.unmount();
	});

	it("restarts Seneschal from a broken module once confirmed", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /health": { status: 200, body: summary(true) },
		});
		const answers = [false, true];
		vi.stubGlobal("confirm", () => answers.shift());
		const { wrapper } = await mountAt("/", HealthView);
		const button = wrapper.find('[data-test="restart-seneschal"]');
		await button.trigger("click");
		await flushPromises();
		expect(restartCore).not.toHaveBeenCalled();
		await button.trigger("click");
		await flushPromises();
		expect(restartCore).toHaveBeenCalledOnce();
		vi.mocked(restartCore).mockResolvedValueOnce(false);
		vi.stubGlobal("confirm", () => true);
		await button.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("Seneschal has not come back yet.");
		wrapper.unmount();
	});
});
