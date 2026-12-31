import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../src/App.vue";
import type { HealthSummary } from "../src/api/types";
import { resetSession } from "../src/session";
import OverviewView from "../src/views/OverviewView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

type Parts = HealthSummary["components"];

function core(components: Parts) {
	fakeCore({
		"GET /setup": { status: 200, body: { needs_account: false } },
		"GET /session": { status: 200, body: SESSION },
		"GET /health": {
			status: 200,
			body: {
				status: "down",
				version: "1.2.3",
				components,
				notices: [],
				restartable: [],
			},
		},
		"GET /characters": {
			status: 200,
			body: [{ character: { id: "butler", name: "Rowan" } }],
		},
		"GET /updates": {
			status: 200,
			body: {
				value: { check: false, url: "https://example.com/" },
				state: {
					current: "1.2.3",
					check: false,
					latest: null,
					newer: false,
					checked_ms: null,
					problem: "",
				},
			},
		},
	});
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

async function overview(components: Parts) {
	core(components);
	const { wrapper } = await mountAt("/", OverviewView);
	await flushPromises();
	const problems = wrapper.findAll('[data-test="problem"]').map((p) => ({
		text: p.text().replace(/\s+/g, " "),
		link: p.find("a").exists() ? p.get("a").attributes("href") : null,
	}));
	return { wrapper, problems };
}

describe("the Overview", () => {
	it("says in plain words what was never set up, with where to do it", async () => {
		const { wrapper, problems } = await overview({
			"core.stt.wyoming": {
				state: "down",
				reason: "no speech-to-text server is configured",
				needs_setup: true,
			},
			"character.butler": {
				state: "degraded",
				reason: "no Home Assistant pipeline uses this character",
				needs_setup: true,
			},
			"core.skill.maths": { state: "ok", reason: "" },
		});
		expect(problems).toEqual([
			{
				text: "Speech recognition isn't set up. Set it up",
				link: "/speech",
			},
			{
				text: "Rowan isn't set up in Home Assistant, so nobody can talk to them. Set it up",
				link: "/setup",
			},
		]);
		expect(wrapper.text()).not.toContain("core.");
		wrapper.unmount();
	});

	it("tells what waits for another part with that part, once", async () => {
		const waits = {
			state: "down",
			reason: "Home Assistant unreachable",
			because: "home_assistant",
		} as const;
		const { wrapper, problems } = await overview({
			"core.skill.timers": waits,
			"core.skill.lists": waits,
			home_assistant: {
				state: "down",
				reason: "Home Assistant unreachable: timed out",
			},
		});
		expect(problems).toHaveLength(1);
		expect(problems[0]?.link).toBe("/connection");
		expect(problems[0]?.text).toContain(
			"The connection to Home Assistant isn't working.",
		);
		expect(problems[0]?.text).toContain("unreachable: timed out.");
		expect(problems[0]?.text).toContain("Waiting for it: Lists, Timers.");
		wrapper.unmount();
	});

	it("shows what waits by itself once the other part is back, and links to its skill", async () => {
		const { wrapper, problems } = await overview({
			home_assistant: { state: "ok", reason: "" },
			"core.skill.lists": {
				state: "down",
				reason: "Home Assistant unreachable",
				because: "home_assistant",
			},
			database: { state: "degraded", reason: "read-only" },
		});
		expect(problems.map((p) => p.link)).toEqual([
			"/skills?open=core.skill.lists",
			null,
		]);
		expect(problems[0]?.text).toContain("The skill “Lists” isn't working.");
		wrapper.unmount();
	});

	it("only says that all is well when it is, and has the rest folded", async () => {
		const { wrapper, problems } = await overview({
			"core.skill.display": {
				state: "ok",
				reason: "no display client connected",
			},
		});
		expect(problems).toEqual([]);
		expect(wrapper.find('[data-test="all-well"]').exists()).toBe(true);
		expect(wrapper.find('[data-test="parts"]').exists()).toBe(false);
		await wrapper.get('[data-test="toggle-parts"]').trigger("click");
		expect(wrapper.get('[data-test="parts"]').text()).toContain(
			"No display client connected.",
		);
		await wrapper.get('[data-test="toggle-version"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-test="check-now"]').exists()).toBe(true);
		wrapper.unmount();
	});
});

describe("the menu", () => {
	it("has every page of the panel once, in its groups", async () => {
		core({});
		const { wrapper, router } = await mountAt("/", App);
		const groups = wrapper.findAll(
			'nav [role="group"], .v-navigation-drawer [role="group"]',
		);
		expect([...new Set(groups.map((g) => g.attributes("aria-label")))]).toEqual(
			["Home", "Household", "Voice", "System"],
		);
		const links = groups.flatMap((g) =>
			g.findAll("a").map((a) => a.attributes("href")),
		);
		const pages = router
			.getRoutes()
			.filter((r) => r.name && !r.meta.public && !r.path.includes(":"))
			.map((r) => r.path);
		expect([...links].sort()).toEqual([...pages].sort());
		wrapper.unmount();
	});
});
