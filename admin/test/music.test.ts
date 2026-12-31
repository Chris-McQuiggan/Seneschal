import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect, VTextField } from "vuetify/components";
import { resetSession } from "../src/session";
import MusicView from "../src/views/MusicView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SETTINGS = "/modules/core.skill.music_assistant/settings";
const settings = (value: object = {}, enabled = true) => ({
	value: { room_player: {}, default_player: null, listeners: {}, ...value },
	json_schema: {},
	module: { enabled },
});
const player = (id: string, name: string, area_id: string | null) => ({
	id: `media_player.${id}`,
	name,
	area_id,
});
const BASE = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
	[`GET ${SETTINGS}`]: { status: 200, body: settings() },
	"GET /music/players": {
		status: 200,
		body: [
			player("shelf", "Shelf", "study"),
			player("desk", "Desk", "study"),
			player("oven", "Oven", "kitchen"),
		],
	},
	"GET /satellites": {
		status: 200,
		body: {
			areas: [
				{ id: "study", name: "Study" },
				{ id: "kitchen", name: "Kitchen" },
			],
			satellites: [],
			timer_satellites: {},
			ringing: {},
		},
	},
	"GET /people": {
		status: 200,
		body: { people: [{ person: { id: "p1", name: "Sam" } }] },
	},
};

beforeEach(() => {
	document.body.innerHTML = "";
});
afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Music page", () => {
	it("chooses speakers and whose music", async () => {
		const calls = fakeCore({
			...BASE,
			[`PUT ${SETTINGS}`]: { status: 200, body: settings() },
		});
		const { wrapper } = await mountAt("/music", MusicView);
		const selects = wrapper.findAllComponents(VSelect);
		// Only the study has a choice to make.
		expect(selects.map((s) => s.props("label"))).toEqual([
			"Study",
			"In rooms without a speaker, use",
		]);
		expect(selects[0]?.props("items")).toHaveLength(3);
		expect(wrapper.text()).toContain("make a group of speakers");
		selects[0]?.vm.$emit("update:modelValue", "media_player.desk");
		selects[1]?.vm.$emit("update:modelValue", "media_player.oven");
		const user = wrapper
			.findAllComponents(VTextField)
			.find((f) => f.props("label") === "Sam's user name in Music Assistant");
		user?.vm.$emit("update:modelValue", " sam ");
		await flushPromises();
		await wrapper.get('[data-test="save-music"]').trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({
			value: {
				room_player: { study: "media_player.desk" },
				default_player: "media_player.oven",
				listeners: { p1: "sam" },
			},
		});
		expect(wrapper.text()).toContain("Saved.");
		wrapper.unmount();
	});

	it("still shows a speaker chosen before that is gone", async () => {
		fakeCore({
			...BASE,
			[`GET ${SETTINGS}`]: {
				status: 200,
				body: settings({ room_player: { kitchen: "media_player.old" } }),
			},
		});
		const { wrapper } = await mountAt("/music", MusicView);
		const kitchen = wrapper
			.findAllComponents(VSelect)
			.find((s) => s.props("label") === "Kitchen");
		expect(kitchen?.props("items")).toContainEqual({
			title: "media_player.old",
			value: "media_player.old",
		});
		wrapper.unmount();
	});

	it("says when the skill is off, or has no speakers", async () => {
		fakeCore({
			...BASE,
			[`GET ${SETTINGS}`]: { status: 200, body: settings({}, false) },
		});
		const off = (await mountAt("/music", MusicView)).wrapper;
		expect(off.get('[data-test="music-off"]').text()).toContain("Skills");
		expect(off.find('[data-test="save-music"]').exists()).toBe(false);
		off.unmount();
		fakeCore({
			...BASE,
			"GET /music/players": { status: 200, body: [] },
			"GET /people": { status: 200, body: { people: [] } },
		});
		const none = (await mountAt("/music", MusicView)).wrapper;
		expect(none.get('[data-test="no-players"]').text()).toContain("Overview");
		expect(none.text()).toContain("Add people on the People page first.");
		none.unmount();
	});

	it("shows what went wrong", async () => {
		fakeCore({
			...BASE,
			"GET /music/players": {
				status: 502,
				body: { error: { code: "x", message: "No answer." } },
			},
			[`PUT ${SETTINGS}`]: {
				status: 422,
				body: { error: { code: "x", message: "Not saved." } },
			},
		});
		const { wrapper } = await mountAt("/music", MusicView);
		expect(wrapper.text()).toContain("No answer.");
		expect(wrapper.find('[data-test="no-players"]').exists()).toBe(false);
		await wrapper.get('[data-test="save-music"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("Not saved.");
		wrapper.unmount();
	});
});
