import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import MonitoringCard from "../src/components/MonitoringCard.vue";
import type { MonitoringToken } from "../src/api/types";
import { restartCore } from "../src/restart";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

vi.mock("../src/restart", () => ({ restartCore: vi.fn(async () => true) }));

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const SENSOR: MonitoringToken = {
	id: 1,
	name: "HA sensor",
	created_ms: 1_800_000_000_000,
	last_used_ms: null,
};

beforeEach(() => {
	document.body.innerHTML = "";
	vi.stubGlobal("confirm", () => true);
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
	vi.mocked(restartCore).mockClear();
});

describe("monitoring tokens", () => {
	it("makes a token, shows it once, and revokes it", async () => {
		let tokens: MonitoringToken[] = [];
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /monitoring-tokens": () => ({ status: 200, body: tokens }),
			"GET /settings/monitoring": {
				status: 200,
				body: {
					value: { prometheus: false, otlp_endpoint: "" },
					otlp_headers_set: false,
					secrets_unlocked: true,
				},
			},
			"PUT /settings/monitoring": (call) => ({
				status: 200,
				body: {
					value: (call.body as { value: object }).value,
					otlp_headers_set: true,
					secrets_unlocked: true,
				},
			}),
			"POST /monitoring-tokens": () => {
				tokens = [SENSOR];
				return {
					status: 201,
					body: { monitoring_token: SENSOR, token: "secret-token" },
				};
			},
			"DELETE /monitoring-tokens/1": () => {
				tokens = [];
				return { status: 204 };
			},
		});
		const { wrapper } = await mountAt("/general", MonitoringCard);
		expect(wrapper.text()).toContain("/api/health");
		await wrapper.find('[data-test="prometheus"] input').setValue(true);
		await flushPromises();
		expect(
			calls.find((c) => c.path === "/settings/monitoring" && c.method === "PUT")
				?.body,
		).toEqual({ value: { prometheus: true, otlp_endpoint: "" } });
		await wrapper
			.find('[data-test="otlp"] input')
			.setValue("http://collector.example:4318");
		await wrapper
			.find('[data-test="otlp-headers"] textarea')
			.setValue("X-Api-Key: k-123");
		const asked: string[] = [];
		vi.stubGlobal("confirm", (q: string) => {
			asked.push(q);
			return !q.includes("Restart Seneschal now");
		});
		await wrapper.find('[data-test="save-otlp"]').trigger("click");
		await flushPromises();
		expect(asked).toHaveLength(1);
		expect(restartCore).not.toHaveBeenCalled();
		expect(calls.at(-1)?.body).toEqual({
			value: {
				prometheus: true,
				otlp_endpoint: "http://collector.example:4318",
			},
			otlp_headers: "X-Api-Key: k-123",
		});
		expect(wrapper.find('[data-test="restart"]').exists()).toBe(true);
		expect(wrapper.find('[data-test="otlp-saved"]').exists()).toBe(true);
		await wrapper.find('[data-test="restart"]').trigger("click");
		await flushPromises();
		expect(restartCore).toHaveBeenCalledOnce();
		// Saving again with nothing changed needs no restart.
		await wrapper.find('[data-test="save-otlp"]').trigger("click");
		await flushPromises();
		expect(asked).toHaveLength(1);
		expect(wrapper.find('[data-test="otlp-saved"]').exists()).toBe(false);
		// Removing headers that were set does.
		await wrapper.find('[data-test="remove-headers"]').trigger("click");
		await flushPromises();
		expect(asked).toHaveLength(2);
		expect(calls.at(-1)?.body).toMatchObject({ otlp_headers: "" });
		expect(wrapper.find('[data-test="otlp-saved"]').exists()).toBe(true);
		vi.stubGlobal("confirm", () => true);
		await wrapper
			.find('[data-test="monitoring-name"] input')
			.setValue("HA sensor");
		await wrapper.find('[data-test="token-form"]').trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.method === "POST")?.body).toEqual({
			name: "HA sensor",
		});
		expect(wrapper.find('[data-test="new-token"]').text()).toContain(
			"Authorization: Bearer secret-token",
		);
		expect(wrapper.find('[data-test="monitoring-tokens"]').text()).toContain(
			"Never",
		);
		await wrapper.find('[data-revoke="1"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(wrapper.find('[data-test="new-token"]').exists()).toBe(false);
		wrapper.unmount();
	});
});
