import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SettingsTransferCard from "../src/components/SettingsTransferCard.vue";
import type { SettingsCheckOut } from "../src/api/types";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const DOC = { version: 1, settings: { identity: { threshold: 0.6 } } };

const CHECK: SettingsCheckOut = {
	base: "abc",
	changes: [
		{ section: "identity", path: "threshold", before: 0.45, after: 0.6 },
		{ section: "module.skill.maths", path: "cup", before: null, after: "us" },
	],
};

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

async function pick(
	wrapper: Awaited<ReturnType<typeof mountAt>>["wrapper"],
	text: string,
): Promise<void> {
	const input = wrapper.find<HTMLInputElement>('[data-test="settings-file"]');
	Object.defineProperty(input.element, "files", {
		value: [new File([text], "seneschal-settings.json")],
		configurable: true,
	});
	await input.trigger("change");
	await flushPromises();
}

describe("settings export and import", () => {
	it("shows the difference, then applies it with the checked base", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"POST /settings/import/check": { status: 200, body: CHECK },
			"POST /settings/import": {
				status: 200,
				body: { sections: ["identity", "module.skill.maths"] },
			},
		});
		const { wrapper } = await mountAt("/general", SettingsTransferCard);
		await pick(wrapper, JSON.stringify(DOC));
		expect(
			calls.find((c) => c.path === "/settings/import/check")?.body,
		).toEqual({
			document: DOC,
		});
		const rows = wrapper.find('[data-test="changes"]').text();
		expect(rows).toContain("identity: threshold");
		expect(rows).toContain("0.45");
		expect(rows).toContain("(not set)");
		await wrapper.find('[data-test="apply-settings"]').trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.path === "/settings/import")?.body).toEqual({
			document: DOC,
			base: "abc",
		});
		expect(wrapper.find('[data-test="applied"]').text()).toContain(
			"identity, module.skill.maths",
		);
		wrapper.unmount();
	});

	it("refuses a file that is not JSON without asking the core", async () => {
		const calls = fakeCore(SIGNED_IN);
		const { wrapper } = await mountAt("/general", SettingsTransferCard);
		await pick(wrapper, "not json");
		expect(wrapper.text()).toContain("That file is not JSON.");
		expect(calls.some((c) => c.path.startsWith("/settings"))).toBe(false);
		wrapper.unmount();
	});

	it("says when nothing would change, and shows the core's problem", async () => {
		let answer = { status: 200, body: { base: "abc", changes: [] } as unknown };
		fakeCore({
			...SIGNED_IN,
			"POST /settings/import/check": () => answer,
		});
		const { wrapper } = await mountAt("/general", SettingsTransferCard);
		await pick(wrapper, JSON.stringify(DOC));
		expect(wrapper.find('[data-test="no-changes"]').exists()).toBe(true);
		answer = {
			status: 422,
			body: {
				error: {
					code: "invalid_settings",
					message: "identity.threshold: too big",
				},
			},
		};
		await pick(wrapper, JSON.stringify(DOC));
		expect(wrapper.text()).toContain("identity.threshold: too big");
		wrapper.unmount();
	});
});
