import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SpeechOut, TranscriptionTest } from "../src/api/types";
import { resetSession } from "../src/session";
import SpeechView from "../src/views/SpeechView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const A = "tcp://stt-a.example:10300";
const B = "tcp://stt-b.example:10300";

function speech(over: Partial<SpeechOut> = {}): SpeechOut {
	return {
		stt: {
			module: "core.stt.wyoming",
			installed: true,
			enabled: true,
			health: { state: "degraded", reason: `${A} failed; using the next` },
			servers: [
				{ uri: A, answered: false },
				{ uri: B, answered: true },
			],
		},
		tts: {
			module: "core.tts.wyoming",
			installed: true,
			enabled: false,
			health: null,
			servers: [],
		},
		speaker_id: null,
		...over,
	};
}

const SETTINGS = {
	value: { servers: [A, B], connect_timeout_ms: 1000 },
	json_schema: {},
	module: { enabled: true, running: true },
};

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

function uris(
	wrapper: {
		findAll: (s: string) => { attributes: (n: string) => string | undefined }[];
	},
	kind: string,
): (string | undefined)[] {
	return wrapper
		.findAll(`[data-test="speech-${kind}"] [data-test="server"]`)
		.map((s) => s.attributes("data-uri"));
}

describe("the Speech page", () => {
	it("lists each kind's servers in order with their health", async () => {
		fakeCore({ ...SIGNED_IN, "GET /speech": { status: 200, body: speech() } });
		const { wrapper } = await mountAt("/speech", SpeechView);
		expect(uris(wrapper, "stt")).toEqual([A, B]);
		const stt = wrapper.find('[data-test="speech-stt"]');
		expect(stt.text()).toContain("Failed last time");
		expect(stt.text()).toContain("using the next");
		const tts = wrapper.find('[data-test="speech-tts"]');
		expect(tts.text()).toContain("Off");
		expect(tts.find('[data-test="no-servers"]').exists()).toBe(true);
		expect(wrapper.find('[data-test="speaker-id"]').text()).toContain(
			"No speaker ID service is paired",
		);
	});

	it("reorders, removes and adds servers, then saves them with the other settings", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /speech": { status: 200, body: speech() },
			"GET /modules/core.stt.wyoming/settings": { status: 200, body: SETTINGS },
			"PUT /modules/core.stt.wyoming/settings": { status: 200, body: SETTINGS },
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		const stt = () => wrapper.find('[data-test="speech-stt"]');
		expect(
			stt().find('[data-test="save-servers"]').attributes("disabled"),
		).toBeDefined();
		await stt().findAll('[data-test="down"]')[0]?.trigger("click");
		expect(uris(wrapper, "stt")).toEqual([B, A]);
		await stt().findAll('[data-test="up"]')[1]?.trigger("click");
		expect(uris(wrapper, "stt")).toEqual([A, B]);
		await stt().findAll('[data-test="remove"]')[0]?.trigger("click");
		await stt().find('[data-test="add-uri"] input').setValue("not a server");
		await stt().find("form").trigger("submit");
		expect(uris(wrapper, "stt")).toEqual([B]);
		await flushPromises();
		expect(stt().text()).toContain("tcp://host:port");
		await stt()
			.find('[data-test="add-uri"] input')
			.setValue(" tcp://stt-c.example:1 ");
		await stt().find("form").trigger("submit");
		expect(uris(wrapper, "stt")).toEqual([B, "tcp://stt-c.example:1"]);
		expect(stt().text()).toContain("Not saved yet");
		await stt().find('[data-test="save-servers"]').trigger("click");
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toEqual({
			value: {
				servers: [B, "tcp://stt-c.example:1"],
				connect_timeout_ms: 1000,
			},
		});
		expect(calls.filter((c) => c.path === "/speech")).toHaveLength(2);
	});

	it.each([
		[{ enabled: false, running: false }, "switched on"],
		[{ enabled: true, running: false }, "did not start"],
		[{ enabled: true, running: true }, "is running"],
	])("says what saving did to a module that is %o", async (module, said) => {
		let servers = [A, B];
		fakeCore({
			...SIGNED_IN,
			"GET /speech": () => {
				const body = speech();
				body.stt.servers = servers.map((uri) => ({ uri, answered: true }));
				return { status: 200, body };
			},
			"GET /modules/core.stt.wyoming/settings": { status: 200, body: SETTINGS },
			"PUT /modules/core.stt.wyoming/settings": (call) => {
				servers = (call.body as { value: { servers: string[] } }).value.servers;
				return { status: 200, body: { ...SETTINGS, module } };
			},
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		await wrapper.findAll('[data-test="remove"]')[0]?.trigger("click");
		await wrapper.find('[data-test="save-servers"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-test="saved"]').text()).toContain(said);
	});

	it("checks what a server offers, or why it cannot be asked", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /speech": { status: 200, body: speech() },
			"POST /speech/describe": (call) =>
				(call.body as { uri: string }).uri === A
					? {
							status: 200,
							body: { uri: A, reachable: false, problem: "refused" },
						}
					: {
							status: 200,
							body: {
								uri: B,
								reachable: true,
								stt: [
									{
										name: "faster-whisper",
										version: "2.5",
										languages: ["en"],
										count: 3,
										installed: 1,
										names: [],
									},
								],
								tts: [],
							},
						},
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		const checks = wrapper.findAll(
			'[data-test="speech-stt"] [data-test="check"]',
		);
		await checks[0]?.trigger("click");
		await checks[1]?.trigger("click");
		await flushPromises();
		const offers = wrapper.findAll('[data-test="offers"]');
		expect(offers[0]?.text()).toContain("Could not be asked: refused.");
		expect(offers[1]?.text()).toContain(
			"faster-whisper 2.5: 1 of 3 models installed; languages en",
		);
		expect(calls.filter((c) => c.path === "/speech/describe")).toHaveLength(2);
	});

	it("shows what a speech-to-text server heard of a spoken sample", async () => {
		const said = "Turn on the kitchen light";
		let out: TranscriptionTest = { said, heard: said, correct: true, ms: 800 };
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /speech": { status: 200, body: speech() },
			"POST /speech/test": () => ({ status: 200, body: out }),
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		async function heard(): Promise<string> {
			await wrapper.find('[data-test="test"]').trigger("click");
			await flushPromises();
			return wrapper.find('[data-test="heard"]').text();
		}
		expect(await heard()).toContain("as said, in 800 ms");
		expect(calls.at(-1)?.body).toEqual({ uri: A });
		out = { said, heard: "kitten light", correct: false, ms: 900 };
		expect(await heard()).toContain(`“kitten light” in 900 ms; “${said}”`);
		out = { said, heard: "", correct: false, ms: 5 };
		expect(await heard()).toContain("Heard nothing in 5 ms");
		out = { said, heard: null, correct: false, ms: 0, problem: "timed out" };
		expect(await heard()).toBe("It could not transcribe: timed out.");
		expect(
			wrapper.find('[data-test="speech-tts"] [data-test="test"]').exists(),
		).toBe(false);
	});

	it("names a server that offers nothing of its kind, and the core's errors", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /speech": {
				status: 200,
				body: speech({
					speaker_id: { state: "down", reason: "not connected" },
				}),
			},
			"POST /speech/describe": {
				status: 200,
				body: { uri: B, reachable: true, stt: [], tts: [] },
			},
			"GET /modules/core.stt.wyoming/settings": {
				status: 422,
				body: {
					error: {
						code: "x",
						message: "It broke.",
						problems: [{ path: "servers.0", message: "Not a server." }],
					},
				},
			},
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		expect(wrapper.find('[data-test="speaker-id"]').text()).toContain(
			"not connected",
		);
		const stt = wrapper.find('[data-test="speech-stt"]');
		await stt.findAll('[data-test="check"]')[1]?.trigger("click");
		await flushPromises();
		expect(stt.text()).toContain("It offers no speech-to-text.");
		await stt.findAll('[data-test="remove"]')[0]?.trigger("click");
		await stt.find('[data-test="save-servers"]').trigger("click");
		await flushPromises();
		expect(stt.text()).toContain("It broke. Not a server.");
	});
});

describe("finding servers on the network", () => {
	it("lists what answers and adds a server to the kind it offers", async () => {
		const P = "tcp://192.0.2.7:10200";
		fakeCore({
			...SIGNED_IN,
			"GET /speech": { status: 200, body: speech() },
			"POST /speech/discover": {
				status: 200,
				body: [
					{
						source: "zeroconf",
						name: "piper",
						info: {
							uri: P,
							reachable: true,
							stt: [],
							tts: [
								{
									name: "piper",
									languages: ["en_GB"],
									count: 1,
									installed: 1,
									names: ["v"],
								},
							],
						},
					},
				],
			},
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		await wrapper.find('[data-test="find-servers"]').trigger("click");
		await flushPromises();
		const row = wrapper.find('[data-test="found"]');
		expect(row.text()).toContain("Announced as piper");
		expect(row.find('[data-test="add-stt"]').exists()).toBe(false);
		await row.find('[data-test="add-tts"]').trigger("click");
		expect(
			wrapper
				.findAll('[data-test="speech-tts"] [data-test="server"]')
				.map((s) => s.attributes("data-uri")),
		).toEqual([P]);
		const add = row.find('[data-test="add-tts"]');
		expect(add.attributes("disabled")).toBeDefined();
		await wrapper
			.find('[data-test="speech-tts"] [data-test="remove"]')
			.trigger("click");
		expect(add.attributes("disabled")).toBeUndefined();
	});

	it("does not add a server listed under its other address", async () => {
		const info = {
			uri: "tcp://192.0.2.7:10300",
			reachable: true,
			stt: [
				{ name: "w", languages: ["en"], count: 1, installed: 1, names: ["m"] },
			],
			tts: [],
		};
		fakeCore({
			...SIGNED_IN,
			"GET /speech": { status: 200, body: speech() },
			"POST /speech/discover": {
				status: 200,
				body: [{ source: "zeroconf", name: "w", info, also: [A] }],
			},
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		await wrapper.find('[data-test="find-servers"]').trigger("click");
		await flushPromises();
		expect(
			wrapper.find('[data-test="add-stt"]').attributes("disabled"),
		).toBeDefined();
	});

	it("keeps an unsaved server when the other kind is saved", async () => {
		const tts = "tcp://192.0.2.7:10200";
		let saved = [A, B];
		fakeCore({
			...SIGNED_IN,
			"GET /speech": () => ({
				status: 200,
				body: speech({
					stt: {
						...speech().stt,
						servers: saved.map((uri) => ({ uri, answered: true })),
					},
				}),
			}),
			"GET /modules/core.stt.wyoming/settings": { status: 200, body: SETTINGS },
			"PUT /modules/core.stt.wyoming/settings": () => {
				saved = [B];
				return { status: 200, body: SETTINGS };
			},
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		const card = wrapper.find('[data-test="speech-tts"]');
		await card.find('[data-test="add-uri"] input').setValue(tts);
		await card.find("form").trigger("submit");
		const stt = wrapper.find('[data-test="speech-stt"]');
		await stt.find('[data-test="remove"]').trigger("click");
		await stt.find('[data-test="save-servers"]').trigger("click");
		await flushPromises();
		expect(uris(wrapper, "stt")).toEqual([B]);
		expect(uris(wrapper, "tts")).toEqual([tts]);
	});

	it("says when nothing answers, and shows errors", async () => {
		let calls = 0;
		fakeCore({
			...SIGNED_IN,
			"GET /speech": { status: 200, body: speech() },
			"POST /speech/discover": () =>
				calls++ === 0
					? { status: 200, body: [] }
					: {
							status: 500,
							body: { error: { code: "x", message: "No network." } },
						},
		});
		const { wrapper } = await mountAt("/speech", SpeechView);
		await wrapper.find('[data-test="find-servers"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-test="none-found"]').exists()).toBe(true);
		await wrapper.find('[data-test="find-servers"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("No network.");
	});
});
