import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { HaSetupInfo, SetupReport } from "../src/api/types";
import { browser } from "../src/navigate";
import { resetSession } from "../src/session";
import SetupView from "../src/views/SetupView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const INFO: HaSetupInfo = {
	ha_url: "http://ha.example:8123",
	announce_address: null,
	deleted: [],
	characters: [
		{
			id: "alpha",
			name: "Alpha",
			language: "en",
			port: 10700,
			voice: "alpha",
			stt_name: "Seneschal - Alpha",
			tts_name: "Seneschal - Alpha voice",
			agent_name: "Seneschal - Alpha agent",
			pipeline_name: "Seneschal - Alpha",
			problems: ["no Home Assistant pipeline uses this character"],
		},
		{
			id: "bravo",
			name: "Bravo",
			language: "de",
			port: 10701,
			voice: "bravo",
			stt_name: "Seneschal - Bravo",
			tts_name: "Seneschal - Bravo voice",
			agent_name: "Seneschal - Bravo agent",
			pipeline_name: "Seneschal - Bravo",
			problems: [],
		},
	],
};

const REPORT: SetupReport = {
	revoked: true,
	characters: [
		{
			character_id: "alpha",
			name: "Alpha",
			entry: "confirmed",
			pipeline: "created",
			pipeline_name: "Seneschal - Alpha",
		},
		{
			character_id: "bravo",
			name: "Bravo",
			entry: "failed",
			pipeline: "skipped",
			pipeline_name: "Seneschal - Bravo",
			problem: "Home Assistant stopped: no_services.",
		},
	],
};

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	resetSession();
});

describe("Set up in Home Assistant", () => {
	it("shows each character and sends the browser to Home Assistant", async () => {
		const go = vi.spyOn(browser, "go").mockImplementation(() => undefined);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": { status: 200, body: INFO },
			"POST /ha-setup/start": {
				status: 200,
				body: { authorize_url: "http://ha.example:8123/auth/authorize?x" },
			},
		});
		const { wrapper } = await mountAt("/setup", SetupView);
		const alpha = wrapper.find('[data-character="alpha"]');
		expect(alpha.text()).toContain("no Home Assistant pipeline");
		expect(wrapper.find('[data-character="bravo"]').text()).toContain("Ready");
		const inputs = wrapper.find("form").findAll("input");
		expect((inputs[0]?.element as HTMLInputElement).value).toBe(
			"http://ha.example:8123",
		);
		expect((inputs[1]?.element as HTMLInputElement).value).toBe(
			window.location.hostname,
		);
		await inputs[1]?.setValue("seneschal.example");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.path === "/ha-setup/start")?.body).toEqual({
			ha_url: "http://ha.example:8123",
			wyoming_host: "seneschal.example",
			remove: [],
			calendar: false,
		});
		expect(go).toHaveBeenCalledWith("http://ha.example:8123/auth/authorize?x");
	});

	it("makes a calendar for alarms unless it is not wanted", async () => {
		vi.spyOn(browser, "go").mockImplementation(() => undefined);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": { status: 200, body: { ...INFO, calendar: true } },
			"POST /ha-setup/start": { status: 200, body: { authorize_url: "x" } },
		});
		const { wrapper } = await mountAt("/setup", SetupView);
		const wanted = (): unknown =>
			calls.filter((c) => c.path === "/ha-setup/start").at(-1)?.body;
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wanted()).toMatchObject({ calendar: true });
		await wrapper.find("[data-make-calendar] input").setValue(false);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wanted()).toMatchObject({ calendar: false });
	});

	it.each([
		[{ calendar: "made" as const }, "Made the calendar"],
		[
			{ calendar: "failed" as const, problem: "Refused (404)." },
			"Refused (404).",
		],
	])("says what became of the calendar", async (calendar, said) => {
		fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": { status: 200, body: INFO },
			"POST /ha-setup/finish": { status: 200, body: { ...REPORT, calendar } },
		});
		const { wrapper } = await mountAt("/setup?code=c&state=s", SetupView);
		await flushPromises();
		expect(wrapper.find("[data-calendar]").text()).toContain(said);
	});

	it("lists the steps to do it by hand", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": {
				status: 200,
				body: { ...INFO, announce_address: "192.0.2.10" },
			},
		});
		const { wrapper } = await mountAt("/setup", SetupView);
		await wrapper.find(".v-expansion-panel-title").trigger("click");
		await flushPromises();
		const steps = wrapper.find('[data-steps="bravo"]').text();
		expect(steps).toContain("host 192.0.2.10 and port 10701");
		expect(steps).toContain("Language: de.");
		expect(steps).toContain("Conversation agent: 'Seneschal - Bravo agent'.");
		expect(steps).toContain("voice 'bravo'");
		expect(steps).toContain("Prefer handling commands locally off");
	});

	it("finishes when Home Assistant sends the browser back", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": { status: 200, body: INFO },
			"POST /ha-setup/finish": { status: 200, body: REPORT },
		});
		const { wrapper, router } = await mountAt(
			"/setup?code=the-code&state=the-state",
			SetupView,
		);
		await flushPromises();
		expect(calls.find((c) => c.path === "/ha-setup/finish")?.body).toEqual({
			code: "the-code",
			state: "the-state",
		});
		expect(router.currentRoute.value.query).toEqual({});
		const alpha = wrapper.find('tr[data-character="alpha"]').text();
		expect(alpha).toContain("Confirmed the discovery");
		expect(alpha).toContain("Created 'Seneschal - Alpha'");
		const bravo = wrapper.findAll('tr[data-character="bravo"]')[0]?.text();
		expect(bravo).toContain("Could not add");
		expect(bravo).toContain("no_services");
		expect(wrapper.text()).not.toContain("could not revoke");
	});

	it("warns when the sign-in was not revoked, and shows errors", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": { status: 200, body: INFO },
			"POST /ha-setup/finish": {
				status: 200,
				body: { ...REPORT, revoked: false },
			},
			"POST /ha-setup/start": {
				status: 422,
				body: {
					error: { code: "invalid", message: "1 problems in the request." },
				},
			},
		});
		const { wrapper } = await mountAt("/setup?code=c&state=s", SetupView);
		await flushPromises();
		expect(wrapper.text()).toContain("could not revoke");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("1 problems in the request.");
	});

	it("says when the sign-in was not ours", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": { status: 500 },
			"POST /ha-setup/finish": {
				status: 409,
				body: {
					error: {
						code: "state_unknown",
						message: "This sign-in was not started here; start again.",
					},
				},
			},
		});
		const { wrapper } = await mountAt("/setup?code=c&state=s", SetupView);
		await flushPromises();
		expect(wrapper.text()).toContain("not started here");
	});

	it("offers to remove deleted characters, and reports what was removed", async () => {
		vi.spyOn(browser, "go").mockImplementation(() => undefined);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /ha-setup": {
				status: 200,
				body: {
					...INFO,
					deleted: [
						{ id: "old", name: "Old", pipeline: true },
						{ id: "older", name: "Older", pipeline: false },
					],
				},
			},
			"POST /ha-setup/start": {
				status: 200,
				body: { authorize_url: "http://ha.example:8123/auth/authorize?x" },
			},
			"POST /ha-setup/finish": {
				status: 200,
				body: {
					...REPORT,
					removed: [
						{
							character_id: "old",
							name: "Old",
							entry: "removed",
							pipeline: "failed",
							problem: "Home Assistant: nope",
						},
					],
				},
			},
		});
		const { wrapper } = await mountAt("/setup?code=c&state=s", SetupView);
		await flushPromises();
		const removed = wrapper.find('[data-removed="old"]').text();
		expect(removed).toContain("Entry: Removed; Pipeline: Could not remove");
		expect(removed).toContain("nope");
		expect(wrapper.find('[data-deleted="old"]').text()).toContain(
			"Old, with Seneschal's pipeline",
		);
		await wrapper.find('[data-deleted="older"] input').setValue(false);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.path === "/ha-setup/start")?.body).toMatchObject(
			{
				remove: ["old"],
			},
		);
	});
});
