import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DisplayOut, DisplaysOut } from "../src/api/types";
import { resetSession } from "../src/session";
import DisplaysView from "../src/views/DisplaysView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const PAIRING = {
	id: 1,
	name: "Kitchen display",
	created_ms: 1,
	last_used_ms: 2,
};

function entry(extra: Partial<DisplayOut> = {}): DisplayOut {
	return {
		pairing: PAIRING,
		connected: false,
		instance: null,
		name: null,
		satellite_device_id: null,
		area_id: null,
		capabilities: [],
		software: "",
		address: null,
		connected_ms: null,
		refusal: null,
		commands: [],
		voice: { disabled_commands: [], speaking_offset_ms: 0 },
		...extra,
	};
}

function displays(list: DisplayOut[]): DisplaysOut {
	return {
		displays: list,
		memory: { forget_after_days: 30 },
		protocol: "0.1",
		fingerprint: "AB:CD",
	};
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Display clients page", () => {
	it("shows each client as it last said it was", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /displays": {
				status: 200,
				body: displays([
					entry({
						connected: true,
						instance: "kitchen",
						software: "reference",
						satellite_device_id: "dev-kitchen",
						capabilities: ["display", "avatar"],
						connected_ms: 3,
					}),
					entry({
						pairing: { ...PAIRING, id: 2, name: "Hall" },
						refusal: "Surface API 0.0 cannot be used",
					}),
					entry({
						pairing: { ...PAIRING, id: 3, name: "Spare", last_used_ms: null },
					}),
					entry({
						pairing: { ...PAIRING, id: 4, name: "Den" },
						area_id: "den",
					}),
				]),
			},
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const row = (id: number) => wrapper.find(`[data-display="${id}"]`).text();
		expect(row(1)).toContain("Connected since");
		expect(row(1)).toContain("kitchen · reference");
		expect(row(1)).toContain("With the satellite dev-kitchen");
		expect(row(1)).toContain("Show the character");
		expect(row(2)).toContain("Refused: Surface API 0.0");
		expect(row(3)).toContain("Not connected yet");
		expect(row(4)).toContain("Not connected; last connected");
		expect(row(4)).toContain("In the area den");
		wrapper.unmount();
	});

	it("pairs a client, shows its token once, and revokes it", async () => {
		vi.stubGlobal("confirm", () => true);
		let paired = false;
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /displays": () => ({
				status: 200,
				body: displays(paired ? [entry()] : []),
			}),
			"POST /displays": () => {
				paired = true;
				return {
					status: 201,
					body: {
						pairing: PAIRING,
						token: "secret-token",
						fingerprint: "AB:CD",
					},
				};
			},
			"DELETE /displays/1": { status: 204 },
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		expect(wrapper.text()).toContain("No display clients are paired.");
		await wrapper.find("input").setValue("Kitchen display");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.method === "POST")?.body).toEqual({
			name: "Kitchen display",
		});
		const shown = wrapper.find('[data-test="new-display"]').text();
		expect(shown).toContain("token: secret-token");
		expect(shown).toContain("fingerprint: AB:CD");
		expect(shown).toContain("protocol: 0.1");

		await wrapper.find('button[aria-label="Revoke"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(wrapper.find('[data-test="new-display"]').exists()).toBe(false);
		wrapper.unmount();
	});

	it("says why the page or a pairing failed", async () => {
		fakeCore({ ...SIGNED_IN, "GET /displays": { status: 500 } });
		const { wrapper } = await mountAt("/displays", DisplaysView);
		expect(wrapper.find(".v-alert").text()).toContain("HTTP 500");
		wrapper.unmount();

		fakeCore({
			...SIGNED_IN,
			"GET /displays": { status: 200, body: displays([]) },
			"POST /displays": {
				status: 422,
				body: { error: { code: "invalid", message: "Name too long." } },
			},
		});
		const second = (await mountAt("/displays", DisplaysView)).wrapper;
		await second.find("input").setValue("x");
		await second.find("form").trigger("submit");
		await flushPromises();
		expect(second.text()).toContain("Name too long.");
		second.unmount();
	});

	it("switches a command off for voice and sets the speaking delay", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /displays": {
				status: 200,
				body: displays([
					entry({
						connected: true,
						instance: "kitchen",
						capabilities: ["display", "avatar"],
						commands: [
							{
								id: "go_home",
								description: "Go to the home screen",
								sentences: ["go home"],
								voice: true,
								unavailable: null,
							},
							{
								id: "close",
								description: "",
								sentences: ["close that"],
								voice: true,
								unavailable: "Nothing is open.",
							},
						],
					}),
				]),
			},
			"PUT /displays/1/voice": { status: 204 },
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const card = wrapper.find('[data-voice="1"]');
		expect(card.text()).toContain("Voice on Kitchen display");
		expect(card.text()).toContain("Go to the home screen");
		expect(card.text()).toContain("Not now: Nothing is open.");
		await card.find('[data-command="go_home"] input').setValue(false);
		await card.find('input[type="number"]').setValue("250");
		const save = card.findAll("button").find((b) => b.text() === "Save");
		await save?.trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
			disabled_commands: ["go_home"],
			speaking_offset_ms: 250,
		});
		expect(wrapper.text()).toContain("Saved.");
		wrapper.unmount();
	});

	it("shows an offline display it remembers, forgets it, and sets how long", async () => {
		vi.stubGlobal("confirm", () => true);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /displays": {
				status: 200,
				body: displays([
					entry({
						instance: "kitchen",
						last_seen_ms: 5,
						commands: [
							{
								id: "go_home",
								description: "Go to the home screen",
								sentences: ["go home"],
								voice: true,
								unavailable: null,
							},
						],
					}),
				]),
			},
			"DELETE /displays/1/remembered": { status: 204 },
			"PUT /displays/memory": { status: 204 },
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const card = wrapper.find('[data-voice="1"]');
		expect(card.text()).toContain("Offline");
		expect(card.text()).toContain("Go to the home screen");
		await card.find('[data-test="forget"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);

		const memory = wrapper.find('[data-test="memory"]');
		await memory.find('input[type="number"]').setValue("90");
		await memory.find("button").trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.path === "/displays/memory")?.body).toEqual({
			forget_after_days: 90,
		});
		await memory.find('input[type="checkbox"]').setValue(true);
		await memory.find("button").trigger("click");
		await flushPromises();
		expect(
			calls.filter((c) => c.path === "/displays/memory").at(-1)?.body,
		).toEqual({
			forget_after_days: null,
		});
		wrapper.unmount();
	});

	it("keeps one client's unsaved changes when another's are saved", async () => {
		const both = [1, 2].map((id) =>
			entry({
				pairing: { ...PAIRING, id, name: `Display ${id}` },
				connected: true,
				instance: `d${id}`,
				capabilities: ["display", "avatar"],
			}),
		);
		fakeCore({
			...SIGNED_IN,
			"GET /displays": { status: 200, body: displays(both) },
			"PUT /displays/1/voice": { status: 204 },
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const delay = (id: number) =>
			wrapper.find<HTMLInputElement>(
				`[data-voice="${id}"] input[type="number"]`,
			);
		const days = wrapper.find<HTMLInputElement>(
			'[data-test="memory"] input[type="number"]',
		);
		await delay(1).setValue("100");
		await delay(2).setValue("300");
		await days.setValue("90");
		const save = wrapper
			.find('[data-voice="1"]')
			.findAll("button")
			.find((b) => b.text() === "Save");
		await save?.trigger("click");
		await flushPromises();
		expect(delay(2).element.value).toBe("300");
		expect(days.element.value).toBe("90");
		wrapper.unmount();
	});
});
