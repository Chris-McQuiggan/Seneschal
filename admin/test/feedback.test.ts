import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect } from "vuetify/components";
import App from "../src/App.vue";
import type { FeedbackReport } from "../src/api/types";
import { makeI18n } from "../src/i18n";
import { makeVuetify } from "../src/plugins/vuetify";
import { makeRouter } from "../src/router";
import { resetSession } from "../src/session";
import FeedbackView from "../src/views/FeedbackView.vue";
import PhrasesView from "../src/views/PhrasesView.vue";
import TracesView from "../src/views/TracesView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const ID = "0af7651916cd43dd8448eb211c80319c";
const REPORT: FeedbackReport = {
	id: 7,
	at_ms: 1_800_000_000_000,
	done: false,
	character_id: "isabeau",
	character: "Isabeau",
	heard: "turn on the lamp",
	expected: "the one in the kitchen",
	reply: "The hall lamp is lit.",
	outcome: "core.ha.done",
	tool: "core.ha.delegate",
	room: "Hall",
	person: "Sam",
	trace_id: ID,
};
const settings = (notify = "", enabled = true) => ({
	value: { notify },
	json_schema: {},
	module: { enabled },
});
const BASE = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
	"GET /feedback": { status: 200, body: [REPORT] },
	"GET /feedback/count": { status: 200, body: { new: 3 } },
	"GET /feedback/notifiers": {
		status: 200,
		body: [{ entity_id: "notify.phone", name: "Phone" }],
	},
	"GET /modules/core.skill.feedback/settings": {
		status: 200,
		body: settings(),
	},
};

beforeEach(() => {
	document.body.innerHTML = "";
});
afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Feedback page", () => {
	it("lists reports, marks one done and deletes it", async () => {
		const calls = fakeCore({
			...BASE,
			"PUT /feedback/7": { status: 200, body: { new: 0 } },
			"DELETE /feedback/7": { status: 200, body: { new: 0 } },
		});
		const { wrapper } = await mountAt("/feedback", FeedbackView);
		const report = wrapper.get('[data-test="report"]');
		for (const text of [
			"turn on the lamp",
			"the one in the kitchen",
			"The hall lamp is lit.",
			"core.ha.delegate",
			"Isabeau · Hall · Sam",
			"New",
		]) {
			expect(report.text()).toContain(text);
		}
		const link = (name: string) =>
			report.get(`[data-test="${name}"]`).attributes("href");
		expect(link("try-again")).toBe("/phrases?try=turn+on+the+lamp");
		expect(link("give-meaning")).toBe("/phrases?phrase=turn+on+the+lamp");
		expect(link("open-trace")).toBe(`/traces?trace=${ID}`);
		await report.get('[data-test="mark-done"]').trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ done: true });
		expect(report.text()).toContain("Mark not done");
		await report.get('[data-test="delete-report"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-test="report"]').exists()).toBe(false);
		expect(wrapper.find('[data-test="no-feedback"]').exists()).toBe(true);
	});

	it("says why reports cannot be read", async () => {
		fakeCore({
			...BASE,
			"GET /feedback": {
				status: 409,
				body: {
					error: { code: "secrets_locked", message: "Secrets are locked." },
				},
			},
		});
		const { wrapper } = await mountAt("/feedback", FeedbackView);
		expect(wrapper.text()).toContain("Secrets are locked.");
	});

	it("chooses whom to notify", async () => {
		const calls = fakeCore({
			...BASE,
			"GET /modules/core.skill.feedback/settings": {
				status: 200,
				body: settings("notify.gone", false),
			},
			"PUT /modules/core.skill.feedback/settings": {
				status: 200,
				body: settings("notify.phone"),
			},
		});
		const { wrapper } = await mountAt("/feedback", FeedbackView);
		expect(wrapper.find('[data-test="feedback-off"]').exists()).toBe(true);
		const select = wrapper.getComponent(VSelect);
		expect(select.props("items")).toEqual([
			{ title: "Nobody", value: "" },
			{ title: "Phone", value: "notify.phone" },
			{ title: "notify.gone", value: "notify.gone" },
		]);
		select.vm.$emit("update:modelValue", "notify.phone");
		await flushPromises();
		await wrapper.get('[data-test="save-notify"]').trigger("click");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({ value: { notify: "notify.phone" } });
		expect(wrapper.find('[data-test="feedback-off"]').exists()).toBe(false);
	});
});

it("counts new feedback in the menu", async () => {
	fakeCore(BASE);
	const router = makeRouter(createMemoryHistory());
	await router.push("/feedback");
	const wrapper = mount(App, {
		global: { plugins: [makeVuetify(), makeI18n(), router] },
	});
	await flushPromises();
	expect(wrapper.find('[data-test="feedback-count"]').exists()).toBe(true);
	// Reading the page counts what it lists.
	expect(wrapper.get('[data-test="feedback-count"]').text()).toContain("1");
});

it("starts a phrase, or tries a request, from a report", async () => {
	const calls = fakeCore({
		...BASE,
		"GET /phrases": { status: 200, body: { phrases: [], languages: ["en"] } },
	});
	const first = await mountAt("/phrases?phrase=light+it+up", PhrasesView);
	const says = first.wrapper.get('[data-test="phrases"] textarea');
	expect((says.element as HTMLTextAreaElement).value).toBe("light it up");
	first.wrapper.unmount();
	await mountAt("/phrases?try=light+it+up", PhrasesView);
	const tried = calls.find((c) => c.path === "/sentences/try");
	expect(tried?.body).toEqual({ text: "light it up", locale: "en" });
});

it("says when a report's trace is gone", async () => {
	fakeCore({ ...BASE, "GET /traces": { status: 200, body: [] } });
	const { wrapper } = await mountAt(`/traces?trace=${ID}`, TracesView);
	expect(wrapper.text()).toContain("no longer kept");
});
