import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CompanionOut, CompanionsOut, Pairing } from "../src/api/types";
import CompanionsCard from "../src/components/CompanionsCard.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const FINGERPRINT = "AB:CD:EF";
const LOCAL: Pairing = {
	id: 1,
	kind: "speaker_id",
	name: "On this host",
	local: true,
	created_ms: 1_800_000_000_000,
	last_used_ms: null,
};
const REMOTE: Pairing = { ...LOCAL, id: 2, name: "Upstairs", local: false };
const IDLE: CompanionOut = {
	kind: "speaker_id",
	paired: true,
	connected: false,
	version: null,
	address: null,
	connected_ms: null,
	state: null,
	reason: "",
	model: "",
	refusal: null,
};

function companions(
	companion: Partial<CompanionOut>,
	pairings: Pairing[] = [LOCAL],
): CompanionsOut {
	return {
		companions: [{ ...IDLE, ...companion }],
		pairings,
		version: "1.0.0",
		fingerprint: FINGERPRINT,
	};
}

async function mountCard() {
	const { wrapper } = await mountAt("/general", CompanionsCard);
	return wrapper;
}

function statusOf(wrapper: Awaited<ReturnType<typeof mountCard>>): string {
	return wrapper.find('[data-test="companion-status"]').text();
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the speaker ID service card", () => {
	it.each([
		[{ paired: false }, "Not set up"],
		[{}, "Paired, but no service is connected"],
		[
			{ refusal: "run the same version as the core" },
			"was refused: run the same version",
		],
		[
			{ connected: true, state: "ok", version: "1.0.0" },
			"Connected, version 1.0.0.",
		],
		[
			{
				connected: true,
				state: "down",
				reason: "getting the speaker model ready",
			},
			"not ready: getting the speaker model ready",
		],
		[{ connected: true, state: "degraded" }, "not ready: degraded"],
	] as [Partial<CompanionOut>, string][])(
		"says how the service is: %o",
		async (companion, text) => {
			fakeCore({
				...SIGNED_IN,
				"GET /companions": { status: 200, body: companions(companion) },
			});
			const wrapper = await mountCard();
			expect(statusOf(wrapper)).toContain(text);
			wrapper.unmount();
		},
	);

	it("lists pairings, naming this host's and when each last connected", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /companions": {
				status: 200,
				body: companions({}, [
					LOCAL,
					{ ...REMOTE, last_used_ms: 1_800_000_000_000 },
				]),
			},
		});
		const wrapper = await mountCard();
		const rows = wrapper.findAll("tbody tr").map((r) => r.text());
		expect(rows[0]).toContain("This host (pairs itself once the service runs)");
		expect(rows[0]).toContain("Never");
		expect(rows[1]).toContain("Upstairs");
		expect(rows[1]).not.toContain("Never");
		wrapper.unmount();
	});

	it("pairs a service on another host and shows its settings once", async () => {
		let listed = [LOCAL];
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /companions": () => ({ status: 200, body: companions({}, listed) }),
			"POST /companions/pairings": () => {
				listed = [LOCAL, REMOTE];
				return {
					status: 201,
					body: {
						pairing: REMOTE,
						token: "secret-token",
						fingerprint: FINGERPRINT,
					},
				};
			},
			"DELETE /companions/pairings/2": () => {
				listed = [LOCAL];
				return { status: 204 };
			},
		});
		vi.stubGlobal("confirm", () => true);
		const wrapper = await mountCard();
		expect(
			wrapper.find('button[type="submit"]').attributes("disabled"),
		).toBeDefined();
		await wrapper.find("input").setValue(" Upstairs ");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.method === "POST")?.body).toEqual({
			kind: "speaker_id",
			name: "Upstairs",
		});
		const settings = wrapper.find('[data-test="new-pairing"]').text();
		expect(settings).toContain(
			`SENESCHAL_CORE_URL=wss://${window.location.host}`,
		);
		expect(settings).toContain("SENESCHAL_PAIRING_TOKEN=secret-token");
		expect(settings).toContain(`SENESCHAL_CORE_FINGERPRINT=${FINGERPRINT}`);
		expect(wrapper.findAll("tbody tr")).toHaveLength(2);

		await wrapper.findAll("tbody tr")[1]?.find("button").trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(wrapper.find('[data-test="new-pairing"]').exists()).toBe(false);
		expect(wrapper.findAll("tbody tr")).toHaveLength(1);
		wrapper.unmount();
	});

	it("asks before revoking, warning that this host's pairing returns at restart", async () => {
		const questions: string[] = [];
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /companions": { status: 200, body: companions({}) },
			"DELETE /companions/pairings/1": {
				status: 404,
				body: { error: { code: "not_found", message: "No such pairing." } },
			},
		});
		vi.stubGlobal("confirm", (q: string) => {
			questions.push(q);
			return questions.length > 1;
		});
		const wrapper = await mountCard();
		const revoke = wrapper.find("tbody tr button");
		await revoke.trigger("click");
		await flushPromises();
		expect(questions[0]).toContain("until Seneschal restarts");
		expect(calls.some((c) => c.method === "DELETE")).toBe(false);
		await revoke.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("No such pairing.");
		wrapper.unmount();
	});

	it("shows why it cannot load or pair", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /companions": { status: 500 },
		});
		let wrapper = await mountCard();
		expect(wrapper.find(".v-alert").text()).toContain("HTTP 500");
		wrapper.unmount();

		fakeCore({
			...SIGNED_IN,
			"GET /companions": {
				status: 200,
				body: companions({ paired: false }, []),
			},
			"POST /companions/pairings": {
				status: 422,
				body: {
					error: { code: "invalid", message: "1 problems in the request." },
				},
			},
		});
		wrapper = await mountCard();
		expect(wrapper.find("tbody").exists()).toBe(false);
		await wrapper.find("input").setValue("Upstairs");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("1 problems in the request.");
		wrapper.unmount();
	});
});
