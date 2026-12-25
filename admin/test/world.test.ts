import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect } from "vuetify/components";
import type { WorldIn, WorldOut } from "../src/api/types";
import { resetSession } from "../src/session";
import WorldView from "../src/views/WorldView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const WORLD: WorldIn = {
	info: { id: "manor", name: "The Manor" },
	meta: { author: "Someone" },
	lore: "# The Manor\n",
	licence: "",
	calendar: {
		holidays: "calendar.holidays",
		entries: [
			{
				id: "fair",
				kind: "world",
				name: "Harvest fair",
				date: { weekday: { month: 9, weekday: "saturday", nth: -1 } },
				length: 3,
			},
		],
	},
	bridges: {
		bridges: [
			{
				source: "season",
				entity_id: null,
				map: { winter: { grounds: "snow" } },
			},
		],
	},
};

function out(
	world: WorldIn | null = WORLD,
	problem: string | null = null,
): WorldOut {
	return {
		world,
		problem,
		today: world
			? {
					date: "2027-12-25",
					days: ["holiday.christmas_day"],
					events: [],
					facts: { grounds: "snow" },
				}
			: null,
		coming: world
			? [
					{
						date: "2027-12-27",
						days: [],
						days_off: ["holiday.christmas_day"],
						events: [],
					},
				]
			: [],
		names: { "holiday.christmas_day": "Christmas Day", fair: "Harvest fair" },
		weather: { "weather.home": "rainy" },
		calendars: ["calendar.holidays"],
		holidays_problem: problem ? null : "cannot read the holidays",
		suns: ["sun.sun"],
		moons: ["sensor.mondphase"],
		settings: { hemisphere: "auto" },
		hemisphere: "south",
	};
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the World page", () => {
	it("shows today, the coming weeks and the calendar", async () => {
		fakeCore({ ...SIGNED_IN, "GET /world": { status: 200, body: out() } });
		const { wrapper } = await mountAt("/world", WorldView);
		const today = wrapper.find('[data-test="today"]').text();
		expect(today).toContain("2027-12-25: Christmas Day");
		expect(wrapper.find('[data-test="holidays-problem"]').text()).toContain(
			"cannot read the holidays",
		);
		expect(today).toContain("grounds = snow");
		expect(wrapper.find('[data-test="coming"]').text()).toContain("day off");
		const fair = wrapper.find('[data-entry="fair"]').text();
		expect(fair).toContain("Harvest fair");
		expect(fair).toContain("The last Saturday of September");
		wrapper.unmount();
	});

	it("adds an event and a bridge, and saves the world", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /world": { status: 200, body: out() },
			"PUT /world": { status: 200, body: out() },
		});
		const { wrapper } = await mountAt("/world", WorldView);
		await wrapper.find('[data-test="add-entry"]').trigger("click");
		await flushPromises();
		const dialog = document.querySelector('[data-test="entry-dialog"]');
		expect(dialog).not.toBeNull();
		const inputs = dialog?.querySelectorAll("input") ?? [];
		const name = inputs[0] as HTMLInputElement;
		const id = inputs[1] as HTMLInputElement;
		name.value = "Midwinter";
		name.dispatchEvent(new Event("input"));
		id.value = "midwinter";
		id.dispatchEvent(new Event("input"));
		await flushPromises();
		(
			document.querySelector('[data-test="keep-entry"]') as HTMLButtonElement
		).click();
		await flushPromises();
		await wrapper.find('[data-test="add-bridge"]').trigger("click");
		const lines = wrapper.findAll('[data-bridge="1"] textarea');
		await lines[0]?.setValue("evening: lamps=lit, hearth=warm");
		await wrapper.find('[data-test="save"]').trigger("click");
		await flushPromises();
		const sent = calls.find((c) => c.method === "PUT")?.body as WorldIn;
		expect(sent.calendar?.holidays).toBe("calendar.holidays");
		expect(sent.calendar?.entries?.map((e) => e.id)).toEqual([
			"fair",
			"midwinter",
		]);
		expect(sent.calendar?.entries?.[1]).toMatchObject({
			kind: "world",
			date: { fixed: { month: 1, day: 1 } },
			day_off: false,
		});
		expect(sent.bridges?.bridges?.[1]).toEqual({
			source: "season",
			entity_id: null,
			map: { evening: { lamps: "lit", hearth: "warm" } },
		});
		expect(wrapper.text()).toContain("Saved.");
		wrapper.unmount();
	});

	it("sets the hemisphere on its own, apart from the world", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /world": { status: 200, body: out() },
			"PUT /world/settings": {
				status: 200,
				body: {
					...out(),
					settings: { hemisphere: "north" },
					hemisphere: "north",
				},
			},
		});
		const { wrapper } = await mountAt("/world", WorldView);
		const select = wrapper.findComponent<typeof VSelect>(
			'[data-test="hemisphere"]',
		);
		expect(select.text()).toContain(
			"From Home Assistant's location (Southern)",
		);
		select.vm.$emit("update:modelValue", "north");
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.path).toBe("/world/settings");
		expect(put?.body).toEqual({ hemisphere: "north" });
		expect(select.text()).toContain("Northern");
		wrapper.unmount();
	});

	it("offers Home Assistant's moon sensors for a moon bridge", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /world": { status: 200, body: out() },
			"PUT /world": { status: 200, body: out() },
		});
		const { wrapper } = await mountAt("/world", WorldView);
		await wrapper.find('[data-test="add-bridge"]').trigger("click");
		const source = wrapper.findComponent<typeof VSelect>(
			'[data-test="source-1"]',
		);
		source.vm.$emit("update:modelValue", "moon");
		await flushPromises();
		const entity = wrapper.find('[data-test="entity-1"]');
		expect(entity.exists()).toBe(true);
		expect(entity.text()).toContain("Moon sensor");
		const lines = wrapper.findAll('[data-bridge="1"] textarea');
		await lines[0]?.setValue("full_moon: wolves=howling");
		await wrapper.find('[data-test="save"]').trigger("click");
		await flushPromises();
		const sent = calls.find((c) => c.method === "PUT")?.body as WorldIn;
		expect(sent.bridges?.bridges?.[1]).toEqual({
			source: "moon",
			entity_id: "sensor.mondphase",
			map: { full_moon: { wolves: "howling" } },
		});
		wrapper.unmount();
	});

	it("says what is wrong with a bridge line, a broken world, or a save", async () => {
		vi.stubGlobal("confirm", () => true);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /world": { status: 200, body: out(null, "calendar.json: bad") },
			"POST /world/reset": { status: 200, body: out() },
		});
		const { wrapper } = await mountAt("/world", WorldView);
		expect(wrapper.find('[data-test="problem"]').text()).toContain(
			"calendar.json: bad",
		);
		await wrapper.find('[data-test="problem"] button').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "POST")).toBe(true);
		const lines = wrapper.findAll('[data-bridge="0"] textarea');
		await lines[0]?.setValue("no colon here");
		await wrapper.find('[data-test="save"]').trigger("click");
		await flushPromises();
		expect(wrapper.find(".v-alert").text()).toContain("does not read as");
		wrapper.unmount();

		fakeCore({
			...SIGNED_IN,
			"GET /world": { status: 200, body: out() },
			"PUT /world": {
				status: 422,
				body: {
					error: { code: "invalid_world", message: "calendar: used twice" },
				},
			},
		});
		const second = (await mountAt("/world", WorldView)).wrapper;
		await second.find('[data-test="save"]').trigger("click");
		await flushPromises();
		expect(second.text()).toContain("calendar: used twice");
		second.unmount();
	});

	it("imports the same file again after it was not confirmed", async () => {
		vi.stubGlobal("confirm", () => false);
		fakeCore({ ...SIGNED_IN, "GET /world": { status: 200, body: out() } });
		const { wrapper } = await mountAt("/world", WorldView);
		const input = wrapper.find<HTMLInputElement>('[data-test="import-file"]');
		const cleared = vi.fn();
		Object.defineProperties(input.element, {
			files: { value: [new File(["PK"], "w.zip")] },
			value: { set: cleared, get: () => "w.zip" },
		});
		await input.trigger("change");
		expect(cleared).toHaveBeenCalledWith("");
		wrapper.unmount();
	});
});
