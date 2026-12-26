import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TraceSummary } from "../src/api/types";
import App from "../src/App.vue";
import { resetSession } from "../src/session";
import TracesView from "../src/views/TracesView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const ID = "0af7651916cd43dd8448eb211c80319c";
const TRACE: TraceSummary = {
	trace_id: ID,
	name: "listen",
	start_ms: 1_800_000_000_000,
	duration_us: 42_000,
	status: "ok",
	spans: 1,
	character: "seneschal",
	outcome: null,
	captured: true,
};
const setting = (enabled: boolean, hours = 24) => ({
	status: 200,
	body: { enabled, hours },
});
const page = (selector: string) => document.querySelector(selector);

beforeEach(() => {
	document.body.innerHTML = "";
	URL.createObjectURL = vi.fn(() => "blob:audio");
	URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("debug capture", () => {
	it("warns on every page while it is on, and not while it is off", async () => {
		for (const enabled of [true, false]) {
			const calls = fakeCore({
				...SIGNED_IN,
				"GET /settings/capture": setting(enabled, 6),
				"GET /audit": { status: 200, body: [] },
			});
			const { wrapper, router } = await mountAt("/audit", App);
			for (const path of ["/audit", "/accounts"]) {
				await router.push(path);
				await flushPromises();
				const warning = wrapper.find('[data-test="capture-warning"]');
				expect(warning.exists()).toBe(enabled);
				if (enabled) {
					expect(warning.text()).toContain("6 hours");
					expect(warning.find("a").attributes("href")).toBe("/traces");
				}
			}
			expect(
				calls.filter((c) => c.path === "/settings/capture").length,
			).toBeGreaterThan(1);
			wrapper.unmount();
			resetSession();
		}
	});

	it("is turned on from the Traces page", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /traces": { status: 200, body: [] },
			"GET /settings/capture": setting(false),
			"PUT /settings/capture": setting(true, 3),
		});
		const { wrapper } = await mountAt("/traces", TracesView);
		await wrapper.find('[data-test="capture-enabled"] input').setValue(true);
		await wrapper.find('[data-test="capture-hours"] input').setValue("3");
		await wrapper.find('[data-test="save-capture"]').trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
			enabled: true,
			hours: 3,
		});
		expect(wrapper.find('[data-test="capture"]').text()).toContain("Saved.");
		wrapper.unmount();
	});

	it("shows what was said, and fetches the audio only when asked", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /settings/capture": setting(true),
			"GET /traces": { status: 200, body: [TRACE] },
			[`GET /traces/${ID}`]: { status: 200, body: [] },
			[`GET /traces/${ID}/capture`]: {
				status: 200,
				body: { text: "open the gate", audio_ms: 1500, truncated: true },
			},
			[`GET /traces/${ID}/audio`]: { status: 200, body: "wav" },
		});
		const { wrapper } = await mountAt("/traces", TracesView);
		const row = wrapper.find(`[data-trace="${ID}"]`);
		expect(row.find('[data-test="captured"]').exists()).toBe(true);
		await row.trigger("click");
		await flushPromises();
		const kept = page('[data-test="capture-kept"]');
		expect(kept?.textContent).toContain("open the gate");
		expect(kept?.textContent).toContain("only its beginning");
		const fetched = () => calls.some((c) => c.path.endsWith("/audio"));
		expect(fetched()).toBe(false);
		(page('[data-test="fetch-audio"]') as HTMLElement).click();
		await flushPromises();
		expect(fetched()).toBe(true);
		expect(page('[data-test="capture-audio"]')?.getAttribute("src")).toBe(
			"blob:audio",
		);
		wrapper.unmount();
		expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:audio");
	});

	it("says when a recording has gone since the list was read", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /settings/capture": setting(true),
			"GET /traces": { status: 200, body: [TRACE] },
			[`GET /traces/${ID}`]: { status: 200, body: [] },
			[`GET /traces/${ID}/capture`]: {
				status: 404,
				body: { error: { code: "not_found", message: "Nothing is kept." } },
			},
		});
		const { wrapper } = await mountAt("/traces", TracesView);
		await wrapper.find(`[data-trace="${ID}"]`).trigger("click");
		await flushPromises();
		expect(page('[data-test="trace"]')?.textContent).toContain(
			"Nothing is kept.",
		);
		wrapper.unmount();
	});

	it("deletes every recording once confirmed", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /settings/capture": setting(false),
			"GET /traces": { status: 200, body: [] },
			"DELETE /captures": { status: 204 },
		});
		const { wrapper } = await mountAt("/traces", TracesView);
		await wrapper.find('[data-test="clear-captures"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(false);
		(page('[data-test="confirm-clear"]') as HTMLElement).click();
		await flushPromises();
		expect(calls.some((c) => c.path === "/captures")).toBe(true);
		expect(calls.filter((c) => c.path === "/traces")).toHaveLength(2);
		wrapper.unmount();
	});
});
