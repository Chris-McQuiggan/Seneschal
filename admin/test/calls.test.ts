import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect } from "vuetify/components";
import PermissionsEditor from "../src/components/PermissionsEditor.vue";
import { makeI18n } from "../src/i18n";
import { makeVuetify } from "../src/plugins/vuetify";
import { resetSession } from "../src/session";
import CallsView from "../src/views/CallsView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const PHONE = "notify.mobile_app_phone";
const settings = (value: object = {}, enabled = true) => ({
	value: { notify: [], ...value },
	json_schema: {},
	module: { enabled },
});
const SETTINGS = "/modules/core.skill.calls/settings";
const QUIET = "/settings/quiet-times";
const quiet = (rooms: object = {}) => ({ status: 200, body: { rooms } });
const BASE = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
	"GET /calls/devices": {
		status: 200,
		body: [
			{ id: "notify.chat", name: "Chat", critical: false },
			{ id: PHONE, name: "Phone", critical: true },
		],
	},
	"GET /satellites": {
		status: 200,
		body: {
			areas: [
				{ id: "study", name: "Study" },
				{ id: "nursery", name: "Nursery" },
			],
			satellites: [],
			timer_satellites: {},
			ringing: {},
		},
	},
	[`GET ${SETTINGS}`]: { status: 200, body: settings() },
	[`GET ${QUIET}`]: quiet(),
	[`PUT ${QUIET}`]: quiet(),
};
/** What the page last sent to a path. */
const sent = (
	calls: { method: string; path: string; body: unknown }[],
	path: string,
) =>
	calls.filter((c) => c.method === "PUT" && c.path.endsWith(path)).at(-1)?.body;

beforeEach(() => {
	document.body.innerHTML = "";
});
afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Messages and help page", () => {
	it("chooses whom to alert and sends a test", async () => {
		const calls = fakeCore({
			...BASE,
			"POST /calls/test": { status: 204, body: null },
			[`PUT ${SETTINGS}`]: {
				status: 200,
				body: settings({ notify: [PHONE] }),
			},
		});
		const { wrapper } = await mountAt("/calls", CallsView);
		const select = wrapper.getComponent(VSelect);
		expect(select.props("items")).toEqual([
			{ title: "Chat (silent if it is muted)", value: "notify.chat" },
			{ title: "Phone", value: PHONE },
		]);
		select.vm.$emit("update:modelValue", [PHONE]);
		await flushPromises();
		await wrapper.get('[data-test="test-device"]').trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ device: PHONE });
		expect(wrapper.get('[data-test="alert-device"]').text()).toContain("Sent.");
		await wrapper.get('[data-test="save-calls"]').trigger("click");
		await flushPromises();
		expect(sent(calls, SETTINGS)).toEqual({ value: { notify: [PHONE] } });
		expect(wrapper.text()).toContain("Saved.");
	});

	it("says why a test was not sent, and keeps a device that is gone", async () => {
		fakeCore({
			...BASE,
			[`GET ${SETTINGS}`]: {
				status: 200,
				body: settings({ notify: ["notify.mobile_app_old"] }),
			},
			"POST /calls/test": {
				status: 502,
				body: { error: { code: "not_sent", message: "No such phone." } },
			},
		});
		const { wrapper } = await mountAt("/calls", CallsView);
		const device = wrapper.get('[data-test="alert-device"]');
		expect(device.text()).toContain("notify.mobile_app_old");
		await wrapper.get('[data-test="test-device"]').trigger("click");
		await flushPromises();
		expect(device.text()).toContain("No such phone.");
	});

	it("sets quiet times, one for each room", async () => {
		const calls = fakeCore({
			...BASE,
			[`GET ${QUIET}`]: quiet({ study: { start: "21:00", end: "08:00" } }),
			[`PUT ${SETTINGS}`]: { status: 200, body: settings() },
		});
		const { wrapper } = await mountAt("/calls", CallsView);
		await wrapper.get('[data-test="add-quiet"]').trigger("click");
		const save = wrapper.get('[data-test="save-calls"]');
		expect(save.attributes("disabled")).toBeDefined();
		const room = wrapper.findAllComponents(VSelect).at(-1)!;
		expect(room.props("items")).toEqual([
			{ title: "Nursery", value: "nursery" },
		]);
		room.vm.$emit("update:modelValue", "nursery");
		await flushPromises();
		await wrapper.get('[data-test="remove-quiet"]').trigger("click");
		await save.trigger("click");
		await flushPromises();
		expect(sent(calls, QUIET)).toEqual({
			rooms: { nursery: { start: "22:00", end: "07:00" } },
		});
	});

	it("shows what is stored while Home Assistant is away, or the skill is off", async () => {
		const away = {
			status: 502,
			body: { error: { code: "ha_unavailable", message: "No answer." } },
		};
		fakeCore({ ...BASE, "GET /calls/devices": away });
		const first = await mountAt("/calls", CallsView);
		expect(first.wrapper.text()).toContain("No answer.");
		expect(first.wrapper.find('[data-test="alert-devices"]').exists()).toBe(
			true,
		);
		first.wrapper.unmount();
		fakeCore({
			...BASE,
			[`GET ${SETTINGS}`]: { status: 200, body: settings({}, false) },
		});
		const { wrapper } = await mountAt("/calls", CallsView);
		expect(wrapper.find('[data-test="calls-off"]').exists()).toBe(true);
	});
});

it("shows a tool for emergencies as always allowed", () => {
	const wrapper = mount(PermissionsEditor, {
		props: {
			modelValue: { denied_skills: ["core.skill.calls"], denied_tools: [] },
			skills: [
				{
					id: "core.skill.calls",
					running: true,
					tools: [
						{
							id: "core.calls.alert",
							description: "",
							read_only: false,
							person: "none",
							person_default: "none",
							always: true,
						},
					],
				},
			],
		},
		global: { plugins: [makeVuetify(), makeI18n()] },
	});
	const box = wrapper.get('[data-tool="core.calls.alert"] input')
		.element as HTMLInputElement;
	expect([box.checked, box.disabled]).toEqual([true, true]);
	expect(wrapper.text()).toContain("Always allowed");
});
