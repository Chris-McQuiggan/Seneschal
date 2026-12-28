import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SpanOut, TraceSummary } from "../src/api/types";
import { resetSession } from "../src/session";
import TracesView from "../src/views/TracesView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const ID = "0af7651916cd43dd8448eb211c80319c";
const TRACE: TraceSummary = {
	trace_id: ID,
	name: "conversation",
	start_ms: 1_800_000_000_000,
	duration_us: 42_000,
	status: "error",
	spans: 3,
	character: "seneschal",
	outcome: "core.error.internal",
};
const SPANS: SpanOut[] = [
	{
		span_id: "a".repeat(16),
		parent_id: null,
		name: "conversation",
		start_ms: 1_800_000_000_000,
		duration_us: 42_000,
		status: "error",
		attributes: { "seneschal.character": "seneschal" },
	},
	{
		span_id: "b".repeat(16),
		parent_id: "a".repeat(16),
		name: "tool",
		start_ms: 1_800_000_000_010,
		duration_us: 30_000,
		status: "error",
		attributes: {
			"seneschal.tool": "core.maths.calculate",
			"error.type": "ValueError",
		},
	},
];

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the Traces page", () => {
	it("lists requests and shows a request's steps", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /traces": { status: 200, body: [TRACE] },
			[`GET /traces/${ID}`]: { status: 200, body: SPANS },
		});
		const { wrapper } = await mountAt("/traces", TracesView);
		const row = wrapper.find(`[data-trace="${ID}"]`);
		expect(row.text()).toContain("core.error.internal");
		expect(row.text()).toContain("42 ms");
		await row.trigger("click");
		await flushPromises();
		const dialog = document.querySelector('[data-test="trace"]');
		expect(dialog?.querySelector('[data-span="tool"]')?.textContent).toContain(
			"tool: core.maths.calculate",
		);
		expect(dialog?.textContent).toContain("30 ms");
		wrapper.unmount();
	});

	it("says when there are no requests yet", async () => {
		fakeCore({ ...SIGNED_IN, "GET /traces": { status: 200, body: [] } });
		const { wrapper } = await mountAt("/traces", TracesView);
		expect(wrapper.find('[data-test="no-traces"]').exists()).toBe(true);
		wrapper.unmount();
	});
});
