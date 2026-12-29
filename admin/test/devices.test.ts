import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect } from "vuetify/components";
import type {
	Choice,
	DevicesOut,
	DisplayOut,
	SatelliteOut,
	Select,
} from "../src/api/types";
import { resetSession } from "../src/session";
import DevicesView from "../src/views/DevicesView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
	"GET /displays": {
		status: 200,
		body: { displays: [], memory: { days: 30 }, protocol: "0.1" },
	},
};

const words: Choice[] = ["no_wake_word", "Hey Jarvis", "Okay Nabu"].map(
	(value) => ({
		value,
	}),
);
const pipelines: Choice[] = [
	{ value: "preferred" },
	{ value: "Alpha", character_id: "alpha", character_name: "Alpha" },
	{ value: "Home Assistant" },
];

function select(
	entity: string,
	current: string | null,
	options: Choice[],
): Select {
	return { entity_id: entity, current, options, available: current !== null };
}

const KITCHEN: SatelliteOut = {
	device_id: "dev-esp",
	name: "Kitchen box",
	entity_id: "assist_satellite.esp",
	online: true,
	ha_area: { id: "kitchen", name: "Kitchen" },
	room_override: null,
	room: { id: "kitchen", name: "Kitchen" },
	slots: [
		{
			index: 1,
			wake_word: select("select.esp_wake_word", "Okay Nabu", words),
			assistant: select("select.esp_assistant", "preferred", pipelines),
		},
		{
			index: 2,
			wake_word: select("select.esp_wake_word_2", "no_wake_word", words),
			assistant: select("select.esp_assistant_2", "preferred", pipelines),
		},
	],
	more: "auto",
	more_ends: true,
};
const WYOMING: SatelliteOut = {
	device_id: "dev-wy",
	name: "wy-sat",
	entity_id: "assist_satellite.wy",
	online: false,
	ha_area: null,
	room_override: null,
	room: null,
	slots: [
		{
			index: 1,
			wake_word: null,
			assistant: select("select.wy_assistant", null, pipelines),
		},
	],
	more: "auto",
	more_ends: false,
};
const BARE: SatelliteOut = { ...WYOMING, device_id: "dev-bare", slots: [] };
const DEVICES: DevicesOut = {
	satellites: [KITCHEN, WYOMING, BARE],
	areas: [
		{ id: "hall", name: "Hall" },
		{ id: "kitchen", name: "Kitchen" },
	],
	timer_satellites: {},
	ringing: {},
};

type Wrapper = Awaited<ReturnType<typeof mountAt>>["wrapper"];

function selectNamed(wrapper: Wrapper, device: string, test: string) {
	const found = wrapper
		.findAllComponents(VSelect)
		.find(
			(s) =>
				s.attributes("data-test") === test &&
				s.element.closest(`[data-device="${device}"]`) !== null,
		);
	if (!found) throw new Error(`no select ${test} on ${device}`);
	return found;
}

function card(wrapper: Wrapper, device: string) {
	return wrapper.find(`[data-device="${device}"]`);
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.unstubAllGlobals();
	resetSession();
});

const PANEL: DisplayOut = {
	pairing: {
		id: 4,
		name: "Kitchen panel",
		created_ms: 0,
		last_used_ms: null,
		satellite_device_id: "dev-esp",
	},
	connected: true,
	instance: "panel-1",
	name: "Kitchen screen",
	capabilities: ["display", "avatar"],
	software: "",
	address: null,
	connected_ms: 0,
	refusal: null,
	commands: [],
	voice: {},
};

describe("the Devices page", () => {
	it("shows the display paired with a satellite and what it can do", async () => {
		const other = {
			...PANEL,
			pairing: { ...PANEL.pairing, id: 5, satellite_device_id: null },
		};
		fakeCore({
			...SIGNED_IN,
			"GET /satellites": { status: 200, body: DEVICES },
			"GET /displays": { status: 200, body: { displays: [PANEL, other] } },
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		const shown = wrapper.findAll('[data-test="display"]');
		expect(shown).toHaveLength(1);
		expect(shown[0]?.element.closest("[data-device]")).toBe(
			card(wrapper, "dev-esp").element,
		);
		expect(shown[0]?.text()).toContain("Kitchen screen");
		expect(shown[0]?.text()).toContain("Show the character");
		expect(shown[0]?.find("a").attributes("href")).toBe("/displays");
		wrapper.unmount();
	});

	it("still lists satellites when the displays cannot be read", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /satellites": { status: 200, body: DEVICES },
			"GET /displays": {
				status: 500,
				body: { error: { code: "x", message: "Displays failed." } },
			},
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		expect(card(wrapper, "dev-esp").exists()).toBe(true);
		expect(wrapper.text()).toContain("Displays failed.");
		wrapper.unmount();
	});

	it("says which satellites that are online cannot ring for another room", async () => {
		const other = { ...KITCHEN, device_id: "dev-other" };
		const rings = { ...KITCHEN, device_id: "dev-rings" };
		const body: DevicesOut = {
			...DEVICES,
			satellites: [KITCHEN, other, rings, WYOMING],
			ringing: {
				"dev-esp": "speaks",
				"dev-other": "no",
				"dev-rings": "rings",
				"dev-wy": "no",
			},
		};
		fakeCore({ ...SIGNED_IN, "GET /satellites": { status: 200, body } });
		const { wrapper } = await mountAt("/devices", DevicesView);
		const note = (device: string) =>
			card(wrapper, device).find('[data-test="ringing"]');
		expect(note("dev-esp").text()).toContain("repeats the words");
		expect(note("dev-other").text()).toContain("can't announce");
		expect(note("dev-rings").exists()).toBe(false);
		expect(note("dev-wy").exists()).toBe(false);
		wrapper.unmount();
	});

	it("lists satellites, their rooms and who answers each wake word", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /satellites": { status: 200, body: DEVICES },
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		const kitchen = card(wrapper, "dev-esp");
		expect(kitchen.text()).toContain("Kitchen box");
		expect(kitchen.text()).toContain("Online");
		expect(kitchen.text()).toContain("Home Assistant's area (Kitchen)");
		expect(kitchen.text()).toContain("Wake word 2");
		const assistant = selectNamed(wrapper, "dev-esp", "assistant-1");
		const titles = (assistant.props("items") as { value: string }[]).map(
			(item) => (assistant.props("itemTitle") as (i: unknown) => string)(item),
		);
		expect(titles).toEqual([
			"Home Assistant's preferred assistant",
			"Alpha (Alpha)",
			"Home Assistant, not a Seneschal character",
		]);
		const wake = selectNamed(wrapper, "dev-esp", "wake-2");
		expect(
			(wake.props("itemTitle") as (i: unknown) => string)({
				value: "no_wake_word",
			}),
		).toBe("None");
		const wy = card(wrapper, "dev-wy");
		expect(wy.text()).toContain("Offline");
		expect(wy.text()).toContain("Home Assistant's area (none)");
		expect(wy.text()).toContain("set on the satellite");
		expect(wy.text()).toContain("cannot reach this satellite");
		expect(wy.find('[data-test="apply"]').exists()).toBe(false);
		expect(
			selectNamed(wrapper, "dev-wy", "assistant-1").props("disabled"),
		).toBe(true);
		expect(card(wrapper, "dev-bare").text()).toContain(
			"offers no wake word or assistant settings",
		);
		expect(wrapper.find('[data-test="timers-lost"]').text()).toContain(
			"Linux Voice Assistant rings its own timers anyway",
		);
	});

	it("applies only what changed and says whether the satellite agreed", async () => {
		let settled = true;
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /satellites": { status: 200, body: DEVICES },
			"PUT /satellites/dev-esp": () => ({
				status: 200,
				body: { satellite: KITCHEN, settled },
			}),
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		const apply = () => card(wrapper, "dev-esp").find('[data-test="apply"]');
		expect(apply().attributes("disabled")).toBeDefined();
		const wake = selectNamed(wrapper, "dev-esp", "wake-2");
		wake.vm.$emit("update:modelValue", "Hey Jarvis");
		await flushPromises();
		const assistant = selectNamed(wrapper, "dev-esp", "assistant-2");
		assistant.vm.$emit("update:modelValue", "Alpha");
		assistant.vm.$emit("update:modelValue", "preferred");
		await flushPromises();
		expect(apply().attributes("disabled")).toBeUndefined();
		await apply().trigger("click");
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toEqual({ wake_word_2: "Hey Jarvis" });
		expect(card(wrapper, "dev-esp").text()).toContain("the satellite agrees");

		settled = false;
		selectNamed(wrapper, "dev-esp", "assistant-1").vm.$emit(
			"update:modelValue",
			"Alpha",
		);
		await flushPromises();
		await apply().trigger("click");
		await flushPromises();
		expect(calls.filter((c) => c.method === "PUT").at(-1)?.body).toEqual({
			assistant_1: "Alpha",
		});
		expect(card(wrapper, "dev-esp").text()).toContain("still disagree");
	});

	it("chooses which satellite holds a room's timers", async () => {
		const SECOND: SatelliteOut = {
			...KITCHEN,
			device_id: "dev-esp2",
			name: "Kitchen shelf",
			entity_id: "assist_satellite.esp2",
		};
		let refuse = false;
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /satellites": {
				status: 200,
				body: {
					...DEVICES,
					satellites: [KITCHEN, SECOND, WYOMING],
					timer_satellites: { kitchen: "dev-esp2" },
				},
			},
			"PUT /areas/kitchen/timer-satellite": () =>
				refuse
					? {
							status: 503,
							body: {
								error: { code: "module_missing", message: "Not installed." },
							},
						}
					: { status: 204 },
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		const timers = wrapper.find('[data-test="timers"]');
		expect(timers.text()).toContain("Kitchen");
		const select = wrapper
			.findAllComponents(VSelect)
			.find((s) => s.attributes("data-area") === "kitchen");
		if (!select) throw new Error("no timers select");
		expect(select.props("modelValue")).toBe("dev-esp2");
		select.vm.$emit("update:modelValue", "");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ device_id: null });
		expect(select.props("modelValue")).toBe("");
		select.vm.$emit("update:modelValue", "dev-esp");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ device_id: "dev-esp" });
		refuse = true;
		select.vm.$emit("update:modelValue", "dev-esp2");
		await flushPromises();
		expect(timers.text()).toContain("Not installed.");
		wrapper.unmount();
	});

	it("sets and clears a room override, and shows errors", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /satellites": { status: 200, body: DEVICES },
			"PUT /satellites/dev-esp/room": (call) => {
				const area = (call.body as { area_id: string | null }).area_id;
				return {
					status: 200,
					body: {
						...KITCHEN,
						room_override: area,
						room: area ? { id: area, name: "Hall" } : KITCHEN.room,
					},
				};
			},
			"PUT /satellites/dev-esp": {
				status: 503,
				body: {
					error: {
						code: "ha_unavailable",
						message: "Home Assistant is not connected",
					},
				},
			},
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		const room = selectNamed(wrapper, "dev-esp", "room");
		room.vm.$emit("update:modelValue", "hall");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ area_id: "hall" });
		expect(selectNamed(wrapper, "dev-esp", "room").props("modelValue")).toBe(
			"hall",
		);
		selectNamed(wrapper, "dev-esp", "room").vm.$emit("update:modelValue", "");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ area_id: null });

		selectNamed(wrapper, "dev-esp", "wake-1").vm.$emit(
			"update:modelValue",
			"Hey Jarvis",
		);
		await flushPromises();
		await card(wrapper, "dev-esp").find('[data-test="apply"]').trigger("click");
		await flushPromises();
		expect(card(wrapper, "dev-esp").text()).toContain(
			"Home Assistant is not connected",
		);
		selectNamed(wrapper, "dev-bare", "room").vm.$emit(
			"update:modelValue",
			"hall",
		);
		await flushPromises();
		expect(card(wrapper, "dev-bare").text()).toContain(
			"No such Admin API path",
		);
	});

	it("chooses whether a satellite listens for more, and says what that costs", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /satellites": { status: 200, body: DEVICES },
			...Object.fromEntries(
				[KITCHEN, WYOMING].map((sat) => [
					`PUT /satellites/${sat.device_id}/more`,
					(call: { body: unknown }) => ({
						status: 200,
						body: { ...sat, ...(call.body as object) },
					}),
				]),
			),
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		const more = (device: string) => {
			const found = selectNamed(wrapper, device, "more");
			const [automatic] = found.props("items") as { title: string }[];
			return [found.props("modelValue"), automatic?.title, found.text()];
		};
		const choose = async (device: string, option: string) => {
			selectNamed(wrapper, device, "more").vm.$emit(
				"update:modelValue",
				option,
			);
			await flushPromises();
			expect(calls.at(-1)?.body).toEqual({ more: option });
		};
		expect(more("dev-esp")).toEqual([
			"auto",
			"Automatic: listens for more",
			expect.stringContaining("Not while something plays"),
		]);
		expect(more("dev-wy")).toEqual([
			"auto",
			"Automatic: does not listen for more",
			expect.stringContaining("needs a display beside it"),
		]);
		await choose("dev-wy", "on");
		expect(more("dev-wy")[2]).toContain("up to 15 seconds");
		await choose("dev-esp", "on");
		expect(more("dev-esp")[2]).toContain("Any music is turned down");
		await choose("dev-esp", "off");
		expect(more("dev-esp")[2]).toContain("before each request");
		await choose("dev-esp", "auto");
		expect(more("dev-esp")[0]).toBe("auto");
		wrapper.unmount();
	});

	it("says when there are no satellites, and when Home Assistant is away", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /satellites": { status: 200, body: { satellites: [], areas: [] } },
		});
		const { wrapper } = await mountAt("/devices", DevicesView);
		expect(wrapper.text()).toContain("no voice satellites yet");
		wrapper.unmount();
		vi.unstubAllGlobals();

		fakeCore({
			...SIGNED_IN,
			"GET /satellites": {
				status: 503,
				body: {
					error: {
						code: "ha_unavailable",
						message: "Home Assistant is not connected",
					},
				},
			},
		});
		const second = await mountAt("/devices", DevicesView);
		expect(second.wrapper.text()).toContain("Home Assistant is not connected");
		expect(second.wrapper.text()).not.toContain("no voice satellites yet");
	});
});
