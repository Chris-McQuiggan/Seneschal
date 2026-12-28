import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SettingsTransferCard from "../src/components/SettingsTransferCard.vue";
import type { SettingsCheckOut } from "../src/api/types";
import { restartCore } from "../src/restart";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

vi.mock("../src/restart", () => ({ restartCore: vi.fn(async () => true) }));

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const DOC = {
	version: 1,
	settings: {
		identity: { threshold: 0.6 },
		"module.core.skill.maths": { cup: "us" },
		rooms: { overrides: "x" },
		"module.core.skill.gone": {},
		world: { hemisphere: "auto" },
	},
};

const CHECK: SettingsCheckOut = {
	base: "abc",
	sections: [
		{
			section: "identity",
			status: "changed",
			problems: [],
			changes: [{ path: "threshold", before: 0.45, after: 0.6 }],
		},
		{
			section: "module.core.skill.gone",
			status: "unknown",
			problems: [{ path: "", message: "No such section." }],
			changes: [],
		},
		{
			section: "module.core.skill.maths",
			status: "changed",
			problems: [],
			changes: [{ path: "cup", before: null, after: "us" }],
		},
		{
			section: "rooms",
			status: "invalid",
			problems: [
				{ path: "overrides", message: "Input should be a valid dictionary" },
			],
			changes: [],
		},
		{ section: "world", status: "unchanged", problems: [], changes: [] },
	],
};

const FIXED: SettingsCheckOut = {
	base: "abc",
	sections: CHECK.sections.map((s) =>
		s.section === "rooms"
			? {
					section: "rooms",
					status: "changed",
					problems: [],
					changes: [{ path: "overrides.a", before: null, after: "kitchen" }],
				}
			: s,
	),
};

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
	vi.mocked(restartCore).mockClear();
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
	it("dry runs the file, then applies the chosen sections with the checked base", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"POST /settings/import/check": { status: 200, body: CHECK },
			"POST /settings/import": {
				status: 200,
				body: { sections: ["identity"], failed: [] },
			},
		});
		const { wrapper } = await mountAt("/general", SettingsTransferCard);
		await pick(wrapper, JSON.stringify(DOC));
		expect(
			calls.find((c) => c.path === "/settings/import/check")?.body,
		).toEqual({ document: DOC });
		const identity = wrapper.find('[data-test="section-identity"]');
		expect(identity.text()).toContain("threshold");
		expect(identity.text()).toContain("0.45");
		expect(
			wrapper.find('[data-test="section-module.core.skill.maths"]').text(),
		).toContain("(not set)");
		expect(wrapper.find('[data-test="section-world"]').exists()).toBe(false);
		const rooms = wrapper.find('[data-test="section-rooms"]');
		expect(rooms.text()).toContain(
			"overrides: Input should be a valid dictionary",
		);
		expect(
			rooms.find('[data-test="choose-section"] input').attributes("disabled"),
		).toBeDefined();
		const gone = wrapper.find('[data-test="section-module.core.skill.gone"]');
		expect(gone.find('[data-test="edit-section"]').exists()).toBe(false);
		expect(wrapper.find('[data-test="problems-note"]').exists()).toBe(true);
		const apply = wrapper.find('[data-test="apply-settings"]');
		expect(apply.text()).toContain("Apply the 2 chosen sections");
		await wrapper
			.find(
				'[data-test="section-module.core.skill.maths"] [data-test="choose-section"] input',
			)
			.setValue(false);
		expect(apply.text()).toContain("Apply the chosen section");
		await apply.trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.path === "/settings/import")?.body).toEqual({
			document: DOC,
			base: "abc",
			sections: ["identity"],
		});
		expect(wrapper.find('[data-test="applied"]').text()).toContain("identity");
		expect(wrapper.find('[data-test="restart-seneschal"]').exists()).toBe(
			false,
		);
		wrapper.unmount();
	});

	it("fixes a section by editing it, and checks the file again", async () => {
		const checks: unknown[] = [];
		const calls = fakeCore({
			...SIGNED_IN,
			"POST /settings/import/check": (call) => {
				checks.push(call.body);
				return { status: 200, body: checks.length === 1 ? CHECK : FIXED };
			},
			"POST /settings/import": {
				status: 200,
				body: {
					sections: ["identity", "module.core.skill.maths", "rooms"],
					failed: [{ section: "rooms", message: "RuntimeError: busy" }],
				},
			},
		});
		const { wrapper } = await mountAt("/general", SettingsTransferCard);
		await pick(wrapper, JSON.stringify(DOC));
		const rooms = () => wrapper.find('[data-test="section-rooms"]');
		await rooms().find('[data-test="edit-section"]').trigger("click");
		const box = rooms().find<HTMLTextAreaElement>(
			'[data-test="section-json"] textarea',
		);
		expect(JSON.parse(box.element.value)).toEqual({ overrides: "x" });
		await box.setValue("{ broken");
		await rooms().find('[data-test="save-section"]').trigger("click");
		await flushPromises();
		expect(rooms().text()).toContain("That is not JSON.");
		expect(checks).toHaveLength(1);
		await box.setValue('{"overrides": {"a": "kitchen"}}');
		await rooms().find('[data-test="save-section"]').trigger("click");
		await flushPromises();
		expect(checks[1]).toEqual({
			document: {
				...DOC,
				settings: { ...DOC.settings, rooms: { overrides: { a: "kitchen" } } },
			},
		});
		expect(rooms().find('[data-test="section-json"]').exists()).toBe(false);
		expect(rooms().text()).toContain("overrides.a");
		const asked: string[] = [];
		vi.stubGlobal("confirm", (q: string) => {
			asked.push(q);
			return false;
		});
		await wrapper.find('[data-test="apply-settings"]').trigger("click");
		await flushPromises();
		expect(asked[0]).toContain("take effect only when Seneschal restarts");
		expect(restartCore).not.toHaveBeenCalled();
		await wrapper.find('[data-test="restart-seneschal"]').trigger("click");
		await flushPromises();
		expect(restartCore).toHaveBeenCalledOnce();
		const sent = calls.find((c) => c.path === "/settings/import")?.body as {
			sections: string[];
		};
		expect(sent.sections).toEqual([
			"identity",
			"module.core.skill.maths",
			"rooms",
		]);
		expect(wrapper.find('[data-test="failed"]').text()).toContain(
			"rooms was stored, but could not be put to use: RuntimeError: busy",
		);
		wrapper.unmount();
	});

	it("refuses a file that is not JSON without asking the core", async () => {
		const calls = fakeCore(SIGNED_IN);
		const { wrapper } = await mountAt("/general", SettingsTransferCard);
		await pick(wrapper, "not json");
		expect(wrapper.text()).toContain("That is not JSON.");
		expect(calls.some((c) => c.path.startsWith("/settings"))).toBe(false);
		wrapper.unmount();
	});

	it("says when nothing would change, and shows the core's problem", async () => {
		let answer = {
			status: 200,
			body: {
				base: "abc",
				sections: [
					{
						section: "identity",
						status: "unchanged",
						problems: [],
						changes: [],
					},
				],
			} as unknown,
		};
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
