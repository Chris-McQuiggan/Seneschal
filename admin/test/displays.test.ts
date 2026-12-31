import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect } from "vuetify/components";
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
		protocols: ["0.2"],
	};
}

const PLACES = {
	satellites: [{ device_id: "dev-kitchen", name: "Kitchen satellite" }],
	areas: [
		{ id: "hall", name: "Hall" },
		{ id: "den", name: "Den" },
	],
};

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
						pairing: { ...PAIRING, satellite_device_id: "dev-kitchen" },
						instance: "kitchen",
						software: "reference",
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
						pairing: { ...PAIRING, id: 4, name: "Den", area_id: "den" },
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
		expect(row(3)).toContain("Not said");
		expect(row(4)).toContain("Not connected; last connected");
		expect(row(4)).toContain("In the area den");
		wrapper.unmount();
	});

	it("pairs a client, shows its code once, and revokes it", async () => {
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
					body: { pairing: PAIRING, code: "seneschal:abc" },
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
			address: window.location.host,
			satellite_device_id: null,
			area_id: null,
		});
		const shown = wrapper.find('[data-test="new-display"]');
		expect(shown.text()).toContain("seneschal:abc");

		const writeText = vi
			.fn()
			.mockRejectedValueOnce(new Error("Not allowed."))
			.mockResolvedValue(undefined);
		vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
		await wrapper.find("input").setValue("Hall display");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		const copy = () =>
			wrapper
				.findAll('[data-test="new-display"] button')
				.find((b) => /Cop/.test(b.text()));
		await copy()?.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("Not allowed.");
		await copy()?.trigger("click");
		await flushPromises();
		expect(writeText).toHaveBeenLastCalledWith("seneschal:abc");
		expect(copy()?.text()).toBe("Copied");

		await wrapper.find('button[aria-label="Revoke"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(wrapper.find('[data-test="new-display"]').exists()).toBe(false);
		wrapper.unmount();
	});

	it("renames a display, and says why when its name is taken", async () => {
		let name = PAIRING.name;
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /displays": () => ({
				status: 200,
				body: displays([entry({ pairing: { ...PAIRING, name } })]),
			}),
			"PUT /displays/1/name": () => {
				if (name !== PAIRING.name) return { status: 204 };
				name = "Dining room display";
				return {
					status: 409,
					body: {
						error: {
							code: "name_taken",
							message: "Another display client is called Hall display.",
						},
					},
				};
			},
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const dialog = () => document.querySelector('[data-test="rename"]');
		await wrapper.find('button[aria-label="Rename"]').trigger("click");
		await flushPromises();
		const field = dialog()?.querySelector("input");
		expect(field?.value).toBe("Kitchen display");
		const say = async (text: string) => {
			field!.value = text;
			field!.dispatchEvent(new Event("input"));
			await flushPromises();
			dialog()!.dispatchEvent(new Event("submit", { cancelable: true }));
			await flushPromises();
		};
		await say("Hall display");
		expect(dialog()?.textContent).toContain(
			"Another display client is called Hall display.",
		);
		await say(" Dining room display ");
		expect(calls.filter((c) => c.method === "PUT").map((c) => c.body)).toEqual([
			{ name: "Hall display" },
			{ name: "Dining room display" },
		]);
		expect(wrapper.find('[data-display="1"]').text()).toContain(
			"Dining room display",
		);
		wrapper.unmount();
	});

	it("says which satellite or area a display is with, and moves it", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /displays": {
				status: 200,
				body: displays([
					entry({
						pairing: { ...PAIRING, satellite_device_id: "dev-kitchen" },
					}),
					entry({ pairing: { ...PAIRING, id: 2, area_id: "hall" } }),
					entry({
						pairing: { ...PAIRING, id: 3, satellite_device_id: "dev-old" },
					}),
					entry({ pairing: { ...PAIRING, id: 4, area_id: "old" } }),
				]),
			},
			"GET /satellites": { status: 200, body: PLACES },
			"POST /displays": {
				status: 201,
				body: { pairing: PAIRING, code: "seneschal:abc" },
			},
			"PUT /displays/2/place": { status: 204 },
			"PUT /displays/1/place": {
				status: 422,
				body: { error: { code: "unknown_area", message: "No such area." } },
			},
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const row = (id: number) => wrapper.find(`[data-display="${id}"]`);
		expect(row(1).text()).toContain("With the satellite Kitchen satellite");
		expect(row(2).text()).toContain("In the area Hall");
		expect(row(3).text()).toContain("Home Assistant no longer has (dev-old)");
		expect(row(4).text()).toContain("Home Assistant no longer has (old)");

		const selects = (test: string) =>
			wrapper
				.findAllComponents(VSelect)
				.filter((s) => s.attributes("data-test") === test);
		const where = selects("where");
		where[1]?.vm.$emit("update:modelValue", "satellite:dev-kitchen");
		await flushPromises();
		expect(calls.find((c) => c.path === "/displays/2/place")?.body).toEqual({
			satellite_device_id: "dev-kitchen",
			area_id: null,
		});
		where[0]?.vm.$emit("update:modelValue", "");
		await flushPromises();
		expect(calls.find((c) => c.path === "/displays/1/place")?.body).toEqual({
			satellite_device_id: null,
			area_id: null,
		});
		expect(wrapper.text()).toContain("No such area.");

		const [place] = selects("place");
		const items = place?.props("items") as { title: string; value: string }[];
		expect(items.map((i) => i.value)).toEqual([
			"",
			"satellite:dev-kitchen",
			"area:hall",
			"area:den",
		]);
		place?.vm.$emit("update:modelValue", "area:den");
		await wrapper.find('[data-test="name"] input').setValue("Den display");
		await wrapper
			.find('[data-test="address"] input')
			.setValue("192.0.2.10:8765");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.method === "POST")?.body).toEqual({
			name: "Den display",
			address: "192.0.2.10:8765",
			satellite_device_id: null,
			area_id: "den",
		});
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
								person: true,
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
		const command = card.find('[data-command="close"]');
		expect(command.text()).toContain("Uses who asked");
		await card.find('[data-test="tell-who"] input').setValue(true);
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
			tell_who: true,
			captions: true,
			reminders: true,
			change_reminders: true,
		});
		expect(wrapper.text()).toContain("Saved.");
		wrapper.unmount();
	});

	it("switches off what was heard and said, for a display that can show it", async () => {
		const both = [1, 2].map((id) =>
			entry({
				pairing: { ...PAIRING, id },
				instance: `d${id}`,
				connected: true,
				capabilities: id === 1 ? ["display", "captions"] : ["display"],
			}),
		);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /displays": { status: 200, body: displays(both) },
			"PUT /displays/1/voice": { status: 204 },
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const card = wrapper.find('[data-voice="1"]');
		const shown = card.find<HTMLInputElement>('[data-test="captions"] input');
		expect(shown.element.checked).toBe(true);
		expect(
			wrapper.find('[data-voice="2"] [data-test="captions"]').exists(),
		).toBe(false);
		await shown.setValue(false);
		const save = card.findAll("button").find((b) => b.text() === "Save");
		await save?.trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({
			captions: false,
		});
		wrapper.unmount();
	});

	it("keeps reminders off a display that can show them, or from being changed there", async () => {
		const both = [1, 2].map((id) =>
			entry({
				pairing: { ...PAIRING, id },
				instance: `d${id}`,
				connected: true,
				capabilities: id === 1 ? ["display", "reminders"] : ["display"],
			}),
		);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /displays": { status: 200, body: displays(both) },
			"PUT /displays/1/voice": { status: 204 },
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		const card = wrapper.find('[data-voice="1"]');
		const input = (name: string) =>
			card.find<HTMLInputElement>(`[data-test="${name}"] input`);
		expect(input("reminders").element.checked).toBe(true);
		expect(input("change-reminders").element.checked).toBe(true);
		expect(
			wrapper.find('[data-voice="2"] [data-test="reminders"]').exists(),
		).toBe(false);
		await input("change-reminders").setValue(false);
		await input("reminders").setValue(false);
		expect(input("change-reminders").element.disabled).toBe(true);
		const save = card.findAll("button").find((b) => b.text() === "Save");
		await save?.trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({
			reminders: false,
			change_reminders: false,
		});
		wrapper.unmount();
	});

	it("offers to say who asked only to a display that wants to know", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /displays": {
				status: 200,
				body: displays([entry({ instance: "kitchen", connected: true })]),
			},
		});
		const { wrapper } = await mountAt("/displays", DisplaysView);
		expect(wrapper.find('[data-voice="1"]').exists()).toBe(true);
		expect(wrapper.find('[data-test="tell-who"]').exists()).toBe(false);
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
