import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { UpdatesOut } from "../src/api/types";
import UpdatesCard from "../src/components/UpdatesCard.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const URL = "https://api.example.com/releases/latest";

function out(
	over: Partial<UpdatesOut["state"]> = {},
	check = true,
): UpdatesOut {
	return {
		value: { check, url: URL },
		state: {
			current: "1.0.0",
			check,
			latest: null,
			newer: false,
			checked_ms: null,
			problem: "",
			...over,
		},
	};
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Updates card", () => {
	it("checks now and shows a newer release with its notes", async () => {
		const latest = {
			version: "1.1.0",
			url: "https://example.com/releases/v1.1.0",
			published: null,
		};
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /updates": { status: 200, body: out() },
			"POST /updates/check": {
				status: 200,
				body: out({ latest, newer: true, checked_ms: 1_800_000_000_000 }),
			},
		});
		const { wrapper } = await mountAt("/general", UpdatesCard);
		expect(wrapper.text()).toContain("This is Seneschal 1.0.0.");
		expect(wrapper.find('[data-test="newer"]').exists()).toBe(false);
		await wrapper.find('[data-test="check-now"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.path === "/updates/check")).toBe(true);
		const newer = wrapper.find('[data-test="newer"]');
		expect(newer.text()).toContain("Seneschal 1.1.0 is available.");
		expect(newer.find("a").attributes("href")).toBe(latest.url);
		expect(wrapper.text()).toContain("Last checked");
	});

	it("says when this is the latest, or why a check failed", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /updates": {
				status: 200,
				body: out({
					latest: {
						version: "1.0.0",
						url: "https://example.com/r",
						published: null,
					},
					problem: "could not check: TimeoutError",
				}),
			},
		});
		const { wrapper } = await mountAt("/general", UpdatesCard);
		expect(wrapper.find('[data-test="up-to-date"]').exists()).toBe(true);
		expect(wrapper.find('[data-test="problem"]').text()).toContain(
			"TimeoutError",
		);
	});

	it("switches daily checks off, keeping the address", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /updates": { status: 200, body: out() },
			"PUT /updates/settings": { status: 200, body: out({}, false) },
		});
		const { wrapper } = await mountAt("/general", UpdatesCard);
		await wrapper.find('[data-test="daily"] input').setValue(false);
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
			value: { check: false, url: URL },
		});
	});

	it("shows the core's errors", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /updates": {
				status: 500,
				body: { error: { code: "x", message: "It broke." } },
			},
		});
		const { wrapper } = await mountAt("/general", UpdatesCard);
		expect(wrapper.text()).toContain("It broke.");
	});
});
