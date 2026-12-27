import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it } from "vitest";
import RetentionCard from "../src/components/RetentionCard.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

afterEach(() => {
	resetSession();
});

describe("the retention card", () => {
	it("shows the periods and saves new ones", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /settings/retention": {
				status: 200,
				body: {
					audit_days: 365,
					match_scores_days: 30,
					traces_days: 7,
					traces_kept: 1000,
					feedback_days: 30,
					snapshots: 7,
				},
			},
			"PUT /settings/retention": {
				status: 200,
				body: {
					audit_days: 90,
					match_scores_days: 30,
					traces_days: 7,
					traces_kept: 1000,
					feedback_days: 30,
					snapshots: 7,
				},
			},
		});
		const { wrapper } = await mountAt("/", RetentionCard);
		const audit = wrapper.find('[data-test="audit_days-value"] input');
		expect((audit.element as HTMLInputElement).value).toBe("365");
		await audit.setValue("90");
		await wrapper.find('[data-test="save-retention"]').trigger("click");
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toEqual({
			audit_days: 90,
			match_scores_days: 30,
			traces_days: 7,
			traces_kept: 1000,
			feedback_days: 30,
			snapshots: 7,
		});
		expect(wrapper.text()).toContain("Saved.");
		wrapper.unmount();
	});

	it("keeps something forever when never delete is on", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /settings/retention": {
				status: 200,
				body: {
					audit_days: 365,
					match_scores_days: null,
					traces_days: 7,
					traces_kept: null,
					feedback_days: 30,
					snapshots: 7,
				},
			},
			"PUT /settings/retention": {
				status: 200,
				body: {
					audit_days: null,
					match_scores_days: 30,
					traces_days: 7,
					traces_kept: 1000,
					feedback_days: 30,
					snapshots: 7,
				},
			},
		});
		const { wrapper } = await mountAt("/", RetentionCard);
		// A value kept forever shows as such, and switching it back gives its default.
		expect(wrapper.find('[data-field="match_scores_days"]').text()).toContain(
			"Never delete",
		);
		expect(wrapper.find('[data-test="match_scores_days-value"]').exists()).toBe(
			false,
		);
		await wrapper.find('[data-test="audit_days-never"] input').setValue(true);
		await wrapper
			.find('[data-test="match_scores_days-never"] input')
			.setValue(false);
		expect(wrapper.find('[data-field="traces_kept"]').text()).toContain(
			"Never delete",
		);
		await wrapper.find('[data-test="traces_days-never"] input').setValue(true);
		await wrapper.find('[data-test="save-retention"]').trigger("click");
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toEqual({
			audit_days: null,
			match_scores_days: 30,
			traces_days: null,
			traces_kept: null,
			feedback_days: 30,
			snapshots: 7,
		});
		wrapper.unmount();
	});

	it("says why a save was refused", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /settings/retention": {
				status: 200,
				body: {
					audit_days: 365,
					match_scores_days: 30,
					traces_days: 7,
					traces_kept: 1000,
					feedback_days: 30,
					snapshots: 7,
				},
			},
			"PUT /settings/retention": {
				status: 422,
				body: {
					error: { code: "invalid", message: "audit_days: too small" },
				},
			},
		});
		const { wrapper } = await mountAt("/", RetentionCard);
		await wrapper.find('[data-test="save-retention"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("audit_days: too small");
		wrapper.unmount();
	});
});
