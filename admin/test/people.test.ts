import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VSelect } from "vuetify/components";
import type { PeopleOut, Person, PersonOut } from "../src/api/types";
import { resetSession } from "../src/session";
import PeopleView from "../src/views/PeopleView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const recorder = vi.hoisted(() => ({
	record: vi.fn(),
	stop: vi.fn(),
	cancel: vi.fn(),
}));

vi.mock("../src/recorder", () => ({
	RATE: 16000,
	MAX_SECONDS: 20,
	record: recorder.record,
}));

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const SAM: Person = {
	id: "p0123456789ab",
	name: "Sam",
	created_ms: 1_800_000_000_000,
	model: null,
	samples: 0,
	enrolled_ms: null,
};

function entry(
	person: Partial<Person>,
	extra: Partial<PersonOut> = {},
): PersonOut {
	return {
		person: { ...SAM, ...person },
		needs_enrolment: false,
		pending_samples: 0,
		...extra,
	};
}

function people(list: PersonOut[], extra: Partial<PeopleOut> = {}): PeopleOut {
	return {
		people: list,
		model: "campplus.onnx",
		settings: { threshold: 0.45, margin: 0.1 },
		min_samples: 3,
		max_samples: 10,
		satellite_samples: 5,
		prompts: ["First sentence.", "Second sentence.", "Third sentence."],
		secrets_unlocked: true,
		...extra,
	};
}

function button(
	wrapper: Awaited<ReturnType<typeof mountAt>>["wrapper"],
	label: string,
) {
	const found = wrapper
		.findAll("button")
		.find((b) => b.attributes("aria-label") === label);
	if (!found) throw new Error(`no button ${label}`);
	return found;
}

beforeEach(() => {
	document.body.innerHTML = "";
	recorder.record.mockReset();
	recorder.stop.mockReset();
	recorder.cancel.mockReset();
	recorder.record.mockResolvedValue({
		stop: recorder.stop,
		cancel: recorder.cancel,
	});
	recorder.stop.mockResolvedValue(new Blob([new Uint8Array(64)]));
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the People page", () => {
	it("lists people with how their voice stands", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /people": {
				status: 200,
				body: people([
					entry({}),
					entry({
						id: "p1",
						name: "Alex",
						model: "campplus.onnx",
						samples: 4,
						enrolled_ms: 1,
					}),
					entry(
						{ id: "p2", name: "Robin", model: "old.onnx", samples: 3 },
						{ needs_enrolment: true },
					),
				]),
			},
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		const rows = wrapper.findAll("tbody tr").map((r) => r.text());
		expect(rows[0]).toContain("Not enrolled");
		expect(rows[1]).toContain("Enrolled from 4 recordings");
		expect(rows[2]).toContain("Needs enrolling again");
		expect(wrapper.find('[data-test="not-ready"]').exists()).toBe(false);
		wrapper.unmount();
	});

	it("says when nobody can be enrolled", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /people": {
				status: 200,
				body: people([entry({})], { model: null }),
			},
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		expect(wrapper.find('[data-test="not-ready"]').text()).toContain(
			"not ready",
		);
		expect(
			button(wrapper, "Enrol their voice").attributes("disabled"),
		).toBeDefined();
		wrapper.unmount();

		fakeCore({
			...SIGNED_IN,
			"GET /people": {
				status: 200,
				body: people([], { secrets_unlocked: false }),
			},
		});
		const locked = (await mountAt("/people", PeopleView)).wrapper;
		expect(locked.text()).toContain("Secrets are locked");
		expect(locked.text()).toContain("No one yet.");
		locked.unmount();
	});

	it("adds, renames and removes people", async () => {
		vi.stubGlobal("confirm", () => true);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": {
				status: 200,
				body: people([entry({ model: "campplus.onnx", samples: 3 })]),
			},
			"POST /people": (call) =>
				(call.body as { name: string }).name === "Sam"
					? {
							status: 409,
							body: {
								error: {
									code: "name_taken",
									message: "Someone is already called Sam.",
								},
							},
						}
					: { status: 201, body: { ...SAM, id: "p2", name: "Alex" } },
			"PUT /people/p0123456789ab": {
				status: 200,
				body: { ...SAM, name: "Sammy" },
			},
			"DELETE /people/p0123456789ab/profile": { status: 200, body: SAM },
			"DELETE /people/p0123456789ab": { status: 204 },
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		const add = wrapper
			.findAll("button")
			.find((b) => b.text() === "Add a person");
		await add?.trigger("click");
		await flushPromises();
		const input = (): HTMLInputElement =>
			document.querySelector(".v-dialog input") as HTMLInputElement;
		const submit = async (): Promise<void> => {
			(
				document.querySelector(".v-dialog form") as HTMLFormElement
			).dispatchEvent(new Event("submit"));
			await flushPromises();
		};
		input().value = "Sam";
		input().dispatchEvent(new Event("input"));
		await submit();
		expect(document.body.textContent).toContain(
			"Someone is already called Sam.",
		);
		input().value = " Alex ";
		input().dispatchEvent(new Event("input"));
		await submit();
		expect(calls.filter((c) => c.method === "POST").at(-1)?.body).toEqual({
			name: "Alex",
			child: false,
		});

		await button(wrapper, "Rename").trigger("click");
		await flushPromises();
		expect(input().value).toBe("Sam");
		input().value = "Sammy";
		input().dispatchEvent(new Event("input"));
		const childBox = document.querySelector(
			'[data-test="child-box"] input',
		) as HTMLInputElement;
		childBox.click();
		await submit();
		expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
			name: "Sammy",
			child: true,
		});

		await button(wrapper, "Remove voice").trigger("click");
		await flushPromises();
		await button(wrapper, "Delete").trigger("click");
		await flushPromises();
		const deletes = calls
			.filter((c) => c.method === "DELETE")
			.map((c) => c.path);
		expect(deletes).toEqual([
			"/people/p0123456789ab/profile",
			"/people/p0123456789ab",
		]);
		wrapper.unmount();
	});

	it("enrols a voice from prompted recordings", async () => {
		let kept = 0;
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": {
				status: 200,
				body: people([entry({}, { pending_samples: 1 })]),
			},
			"POST /people/p0123456789ab/samples?rate=16000&channels=1": () => {
				kept += 1;
				return kept === 2
					? {
							status: 200,
							body: { accepted: false, speech_ms: 300, samples: 1 },
						}
					: {
							status: 200,
							body: {
								accepted: true,
								speech_ms: 2000,
								samples: kept === 1 ? 2 : 3,
							},
						};
			},
			"POST /people/p0123456789ab/enrolment/start": {
				status: 200,
				body: entry({}, { pending_samples: 1, prompt: "Second sentence." }),
			},
			"POST /people/p0123456789ab/enrolment": {
				status: 200,
				body: { ...SAM, model: "campplus.onnx", samples: 3 },
			},
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		await button(wrapper, "Enrol their voice").trigger("click");
		await flushPromises();
		const q = (test: string): HTMLElement =>
			document.querySelector(`[data-test="${test}"]`) as HTMLElement;
		expect(q("password")).toBeNull();
		q("start").click();
		await flushPromises();
		expect(
			calls.find((c) => c.path.endsWith("/enrolment/start"))?.body,
		).toEqual({ satellite: null, password: null });
		expect(q("samples").textContent).toContain("1 of at least 3");
		const firstPrompt = q("prompt").textContent;
		expect(firstPrompt).toContain("Second sentence.");
		expect((q("finish") as HTMLButtonElement).disabled).toBe(true);

		const take = async (): Promise<void> => {
			q("record").click();
			await flushPromises();
			q("record").click();
			await flushPromises();
		};
		await take();
		expect(q("note").textContent).toContain("Recording used.");
		expect(q("prompt").textContent).not.toBe(firstPrompt);
		await take();
		expect(q("note").textContent).toContain("Too little speech");
		await take();
		expect(q("samples").textContent).toContain("3 of at least 3");
		const upload = calls.find(
			(c) => c.method === "POST" && c.path.includes("/samples"),
		);
		expect(upload?.path).toBe(
			"/people/p0123456789ab/samples?rate=16000&channels=1",
		);
		expect(recorder.stop).toHaveBeenCalledTimes(3);

		(q("finish") as HTMLButtonElement).click();
		await flushPromises();
		expect(
			calls.some((c) => c.path === "/people/p0123456789ab/enrolment"),
		).toBe(true);
		expect(document.querySelector('[data-test="prompt"]')).toBeNull();
		wrapper.unmount();
	});

	it("says when the microphone cannot be used, and cancels an enrolment", async () => {
		recorder.record.mockRejectedValueOnce(new Error("Permission denied"));
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": {
				status: 200,
				body: people([entry({}, { pending_samples: 2 })]),
			},
			"POST /people/p0123456789ab/enrolment/start": {
				status: 200,
				body: entry({}),
			},
			"DELETE /people/p0123456789ab/enrolment": { status: 204 },
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		await button(wrapper, "Enrol their voice").trigger("click");
		await flushPromises();
		(document.querySelector('[data-test="start"]') as HTMLElement).click();
		await flushPromises();
		const record = document.querySelector(
			'[data-test="record"]',
		) as HTMLElement;
		record.click();
		await flushPromises();
		expect(document.body.textContent).toContain("Permission denied");
		record.click();
		await flushPromises();
		const cancel = [...document.querySelectorAll(".v-dialog button")].find(
			(b) => b.textContent?.trim() === "Cancel",
		) as HTMLElement;
		cancel.click();
		await flushPromises();
		expect(recorder.cancel).toHaveBeenCalled();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		wrapper.unmount();
	});

	it("enrols a child through a satellite, confirmed by a password", async () => {
		vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
		const KID = { ...SAM, child: true };
		const KITCHEN = {
			device_id: "dev-kitchen",
			entity_id: "assist_satellite.kitchen",
			name: "Kitchen satellite",
			online: true,
			ha_area: null,
			room: null,
			room_override: null,
			slots: [],
		};
		let polls = 0;
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": () => {
				polls += 1;
				if (polls === 1) return { status: 200, body: people([entry(KID)]) };
				if (polls === 2)
					return {
						status: 200,
						body: people([
							entry(KID, {
								pending_samples: 2,
								enrolling_satellite: "dev-kitchen",
								prompt: "Third sentence.",
							}),
						]),
					};
				return {
					status: 200,
					body: people([
						entry({
							...KID,
							model: "campplus.onnx",
							samples: 5,
							enrolled_ms: 2,
						}),
					]),
				};
			},
			"GET /satellites": {
				status: 200,
				body: {
					satellites: [
						KITCHEN,
						{ ...KITCHEN, device_id: "dev-hall", name: "Hall", online: false },
					],
					areas: [],
				},
			},
			"POST /people/p0123456789ab/enrolment/start": (call) =>
				(call.body as { password: string }).password === "right"
					? {
							status: 200,
							body: entry(KID, {
								enrolling_satellite: "dev-kitchen",
								prompt: "First sentence.",
							}),
						}
					: {
							status: 401,
							body: {
								error: {
									code: "password_wrong",
									message: "That password is not right.",
								},
							},
						},
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		expect(wrapper.find('[data-test="child"]').text()).toBe("Child");
		await button(wrapper, "Enrol their voice").trigger("click");
		await flushPromises();
		const q = (test: string): HTMLElement =>
			document.querySelector(`[data-test="${test}"]`) as HTMLElement;
		const radios = [
			...document.querySelectorAll('[data-test="way"] input'),
		] as HTMLInputElement[];
		expect(radios).toHaveLength(3);
		expect(radios[2]?.disabled).toBe(true);
		expect(document.body.textContent).toContain("Hall (offline)");
		radios[1]?.click();
		await flushPromises();
		expect((q("start") as HTMLButtonElement).disabled).toBe(true);

		const password = q("password").querySelector("input") as HTMLInputElement;
		password.value = "wrong";
		password.dispatchEvent(new Event("input"));
		await flushPromises();
		q("start").click();
		await flushPromises();
		expect(document.body.textContent).toContain("That password is not right.");
		password.value = "right";
		password.dispatchEvent(new Event("input"));
		await flushPromises();
		q("start").click();
		await flushPromises();
		expect(
			calls.filter((c) => c.path.endsWith("/enrolment/start")).at(-1)?.body,
		).toEqual({ satellite: "dev-kitchen", password: "right" });
		expect(document.body.textContent).toContain("On Kitchen satellite");
		expect(q("prompt").textContent).toContain("First sentence.");

		await vi.advanceTimersByTimeAsync(2000);
		await flushPromises();
		expect(q("prompt").textContent).toContain("Third sentence.");
		expect(q("samples").textContent).toContain("2 of 5");

		await vi.advanceTimersByTimeAsync(2000);
		await flushPromises();
		expect(document.querySelector('[data-test="prompt"]')).toBeNull();
		expect(wrapper.text()).toContain("Enrolled from 5 recordings");
		vi.useRealTimers();
		wrapper.unmount();
	});

	it("says when an enrolment through a satellite ends unfinished", async () => {
		vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": { status: 200, body: people([entry({})]) },
			"GET /satellites": {
				status: 200,
				body: {
					satellites: [
						{
							device_id: "dev-kitchen",
							entity_id: "assist_satellite.kitchen",
							name: "Kitchen satellite",
							online: true,
							ha_area: null,
							room: null,
							room_override: null,
							slots: [],
						},
					],
					areas: [],
				},
			},
			"POST /people/p0123456789ab/enrolment/start": {
				status: 200,
				body: entry({}, { enrolling_satellite: "dev-kitchen", prompt: "x" }),
			},
			"DELETE /people/p0123456789ab/enrolment": { status: 204 },
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		await button(wrapper, "Enrol their voice").trigger("click");
		await flushPromises();
		(
			document.querySelectorAll('[data-test="way"] input')[1] as HTMLElement
		).click();
		await flushPromises();
		(document.querySelector('[data-test="start"]') as HTMLElement).click();
		await flushPromises();
		await vi.advanceTimersByTimeAsync(2000);
		await flushPromises();
		expect(document.body.textContent).toContain("ended before it finished");
		const cancel = [...document.querySelectorAll(".v-dialog button")].find(
			(b) => b.textContent?.trim() === "Cancel",
		) as HTMLElement;
		cancel.click();
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		vi.useRealTimers();
		wrapper.unmount();
	});

	it("downloads what is kept about a person", async () => {
		const made = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:x");
		const clicked = vi
			.spyOn(HTMLAnchorElement.prototype, "click")
			.mockImplementation(() => undefined);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": { status: 200, body: people([entry({})]) },
			"GET /people/p0123456789ab/export": {
				status: 200,
				body: { format: "seneschal-person" },
			},
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		await button(wrapper, "Download what is kept about them").trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.path === "/people/p0123456789ab/export")).toBe(
			true,
		);
		expect(made).toHaveBeenCalled();
		expect(clicked).toHaveBeenCalled();
		made.mockRestore();
		clicked.mockRestore();
		wrapper.unmount();
	});

	it("shows recent match scores and saves the matching settings", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": {
				status: 200,
				body: people([entry({ model: "campplus.onnx", samples: 3 })]),
			},
			"GET /people/p0123456789ab/scores": {
				status: 200,
				body: [
					{
						at_ms: 1_800_000_000_000,
						score: 0.71234,
						margin: 0.4,
						accepted: true,
					},
					{
						at_ms: 1_800_000_100_000,
						score: 0.4,
						margin: 0.05,
						accepted: false,
					},
				],
			},
			"PUT /settings/identity": (call) => ({ status: 200, body: call.body }),
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		await button(wrapper, "Recent match scores").trigger("click");
		await flushPromises();
		const text = document.body.textContent ?? "";
		expect(text).toContain("0.71");
		expect(text).toContain("Recognised");
		expect(text).toContain("Not sure enough");

		const inputs = wrapper.findAll('input[type="number"]');
		await inputs[0]?.setValue("0.6");
		await wrapper.findAll("form").at(-1)?.trigger("submit");
		await flushPromises();
		expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
			threshold: 0.6,
			margin: 0.1,
		});
		expect(wrapper.text()).toContain("Saved.");
		wrapper.unmount();
	});

	it("sets what each tool needs of a person", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /people": { status: 200, body: people([]) },
			"GET /skills": {
				status: 200,
				body: [
					{
						id: "core.skill.clock",
						running: true,
						tools: [
							{
								id: "core.clock.time",
								description: "Say the time",
								read_only: true,
								person: "none",
								person_default: "none",
							},
						],
					},
					{ id: "skill.off", running: false, tools: [] },
				],
			},
			"PUT /tools/core.clock.time/person": { status: 204 },
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		const needs = wrapper.get('[data-test="needs"]');
		expect(needs.text()).toContain("Who can ask for what");
		// Folded, by skill.
		expect(needs.find('[data-tool="core.clock.time"]').exists()).toBe(false);
		expect(needs.find('[data-test="asking"]').exists()).toBe(false);
		await needs.get('[data-skill="core.skill.clock"] button').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-tool="core.clock.time"]').text()).toContain(
			"Say the time",
		);
		const select = wrapper.findComponent(VSelect);
		select.vm.$emit("update:modelValue", "voice");
		await flushPromises();
		expect(needs.get('[data-test="asking"]').text()).toBe(
			"1 not for just anyone",
		);
		select.vm.$emit("update:modelValue", "none");
		await flushPromises();
		const puts = calls.filter((c) => c.method === "PUT").map((c) => c.body);
		expect(puts).toEqual([{ person: "voice" }, { person: null }]);
		wrapper.unmount();
	});

	it("shows why the page cannot load", async () => {
		fakeCore({ ...SIGNED_IN, "GET /people": { status: 500 } });
		const { wrapper } = await mountAt("/people", PeopleView);
		expect(wrapper.find(".v-alert").text()).toContain("HTTP 500");
		wrapper.unmount();
	});

	it("never leaves the microphone on", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /people": { status: 200, body: people([entry({})]) },
			"POST /people/p0123456789ab/enrolment/start": {
				status: 200,
				body: entry({}),
			},
			"DELETE /people/p0123456789ab/enrolment": { status: 204 },
		});
		const { wrapper } = await mountAt("/people", PeopleView);
		const press = async (selector: string) => {
			(document.querySelector(selector) as HTMLElement).click();
			await flushPromises();
		};
		const open = async () => {
			await button(wrapper, "Enrol their voice").trigger("click");
			await flushPromises();
			await press('[data-test="start"]');
		};

		// Allowed only after the dialog was closed.
		let allow: (value: unknown) => void = () => undefined;
		recorder.record.mockReturnValueOnce(new Promise((r) => (allow = r)));
		await open();
		await press('[data-test="record"]');
		await press('[data-test="record"]'); // asked once, however often it is pressed
		expect(recorder.record).toHaveBeenCalledOnce();
		const cancel = [...document.querySelectorAll(".v-dialog button")].find(
			(b) => b.textContent?.trim() === "Cancel",
		) as HTMLElement;
		cancel.click();
		await flushPromises();
		allow({ stop: recorder.stop, cancel: recorder.cancel });
		await flushPromises();
		expect(recorder.cancel).toHaveBeenCalledTimes(1);

		// The page is left while recording.
		await open();
		await press('[data-test="record"]');
		wrapper.unmount();
		expect(recorder.cancel).toHaveBeenCalledTimes(2);
	});
});
