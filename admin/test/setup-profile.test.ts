import type { VueWrapper } from "@vue/test-utils";
import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
	HaSetupInfo,
	ProfilePlan,
	ServerInfo,
	SpeechOut,
} from "../src/api/types";
import { resetSession } from "../src/session";
import SetupView from "../src/views/SetupView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const INFO: HaSetupInfo = {
	ha_url: "http://homeassistant.example:8123",
	announce_address: null,
	deleted: [],
	characters: [],
};
const KIND = {
	module: "",
	installed: true,
	enabled: true,
	health: null,
	servers: [],
};
const SPEECH: SpeechOut = {
	stt: { ...KIND, module: "core.stt.wyoming" },
	tts: { ...KIND, module: "core.tts.wyoming" },
	speaker_id: null,
};
const SETTINGS = {
	value: { servers: ["tcp://old.example:10300"], connect_timeout_ms: 1000 },
	json_schema: {},
	module: { enabled: true, running: true },
};

function server(uri: string, kind: "stt" | "tts", name: string): ServerInfo {
	const program = {
		name,
		languages: ["en"],
		count: 1,
		installed: 1,
		names: ["m"],
	};
	return { uri, reachable: true, [kind]: [program] };
}

function plan(over: Partial<ProfilePlan> = {}): ProfilePlan {
	return {
		profile: "all_local",
		host: "",
		home_assistant: false,
		stt: [server("tcp://whisper:10300", "stt", "faster-whisper")],
		tts: [server("tcp://piper:10200", "tts", "piper")],
		missed: [],
		...over,
	};
}

async function mountSetup(answers: Parameters<typeof fakeCore>[0]) {
	const calls = fakeCore({
		...SIGNED_IN,
		"GET /ha-setup": { status: 200, body: INFO },
		...answers,
	});
	const { wrapper } = await mountAt("/setup", SetupView);
	return { calls, wrapper };
}

function step(wrapper: VueWrapper) {
	return wrapper.find('[data-test="setup-speech"]');
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
});

describe("the setup wizard's speech step", () => {
	it("finds this computer's servers and saves both lists", async () => {
		const { calls, wrapper } = await mountSetup({
			"POST /speech/profile": { status: 200, body: plan() },
			"GET /speech": { status: 200, body: SPEECH },
			"GET /modules/core.stt.wyoming/settings": { status: 200, body: SETTINGS },
			"PUT /modules/core.stt.wyoming/settings": { status: 200, body: SETTINGS },
			"GET /modules/core.tts.wyoming/settings": { status: 200, body: SETTINGS },
			"PUT /modules/core.tts.wyoming/settings": { status: 200, body: SETTINGS },
		});
		expect(step(wrapper).find('[data-test="host"]').exists()).toBe(false);
		await step(wrapper).find('[data-test="look"]').trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.path === "/speech/profile")?.body).toEqual({
			profile: "all_local",
			host: "",
			keep_local: true,
		});
		expect(step(wrapper).find('[data-kind="stt"]').text()).toContain(
			"faster-whisper at tcp://whisper:10300",
		);
		await step(wrapper).find('[data-test="use"]').trigger("click");
		await flushPromises();
		const puts = calls.filter((c) => c.method === "PUT");
		expect(puts.map((c) => [c.path, c.body])).toEqual([
			[
				"/modules/core.stt.wyoming/settings",
				{
					value: { servers: ["tcp://whisper:10300"], connect_timeout_ms: 1000 },
				},
			],
			[
				"/modules/core.tts.wyoming/settings",
				{ value: { servers: ["tcp://piper:10200"], connect_timeout_ms: 1000 } },
			],
		]);
		expect(step(wrapper).find('[data-test="saved"]').exists()).toBe(true);
	});

	it("says how to start servers that are missing here", async () => {
		const { wrapper } = await mountSetup({
			"POST /speech/profile": { status: 200, body: plan({ stt: [], tts: [] }) },
			"GET /speech": { status: 200, body: SPEECH },
		});
		await step(wrapper).find('[data-test="look"]').trigger("click");
		await flushPromises();
		const missing = step(wrapper).findAll('[data-test="missing"]');
		expect(missing).toHaveLength(2);
		expect(missing[0]?.text()).toContain("docker compose --profile whisper");
		expect(
			step(wrapper).find('[data-test="use"]').attributes("disabled"),
		).toBeDefined();
	});

	it("uses another computer, starting from Home Assistant's", async () => {
		const ha = plan({
			profile: "remote_speech",
			host: "homeassistant.example",
			home_assistant: true,
			stt: [],
			tts: [
				server("tcp://homeassistant.example:10200", "tts", "piper"),
				server("tcp://piper:10200", "tts", "piper"),
			],
		});
		const { calls, wrapper } = await mountSetup({
			"POST /speech/profile": { status: 200, body: ha },
			"GET /speech": { status: 200, body: SPEECH },
			"GET /modules/core.tts.wyoming/settings": { status: 200, body: SETTINGS },
			"PUT /modules/core.tts.wyoming/settings": { status: 200, body: SETTINGS },
		});
		await step(wrapper)
			.find('[data-test="remote-speech"] input')
			.setValue(true);
		const host = step(wrapper).find('[data-test="host"] input');
		expect((host.element as HTMLInputElement).value).toBe(
			"homeassistant.example",
		);
		await step(wrapper).find('[data-test="keep-local"] input').setValue(false);
		await step(wrapper).find('[data-test="look"]').trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.path === "/speech/profile")?.body).toEqual({
			profile: "remote_speech",
			host: "homeassistant.example",
			keep_local: false,
		});
		const stt = step(wrapper).find('[data-kind="stt"]');
		expect(stt.text()).toContain("turn on Show disabled ports, enter 10300");
		expect(step(wrapper).find('[data-kind="tts"]').text()).toContain(
			"used if the first is off",
		);
		await step(wrapper).find('[data-test="use"]').trigger("click");
		await flushPromises();
		// Nothing found for speech recognition: its list is left as it was.
		expect(calls.filter((c) => c.method === "PUT").map((c) => c.path)).toEqual([
			"/modules/core.tts.wyoming/settings",
		]);
	});

	it("says when only the fallback answered, and what saving takes out", async () => {
		const { wrapper } = await mountSetup({
			"POST /speech/profile": {
				status: 200,
				body: plan({ profile: "remote_speech", host: "speech.example" }),
			},
			"GET /speech": {
				status: 200,
				body: {
					...SPEECH,
					stt: {
						...SPEECH.stt,
						servers: [
							{ uri: "tcp://mine.example:10300", answered: true },
							{ uri: "tcp://whisper:10300", answered: true },
						],
					},
				},
			},
		});
		await step(wrapper).find('[data-test="look"]').trigger("click");
		await flushPromises();
		const stt = step(wrapper).find('[data-kind="stt"]');
		expect(stt.text()).toContain("faster-whisper at tcp://whisper:10300");
		expect(stt.find('[data-test="missing"]').text()).toContain(
			"Nothing on speech.example answered on port 10300",
		);
		const replaced = stt.find('[data-test="replaced"]').text();
		expect(replaced).toContain("tcp://mine.example:10300");
		expect(replaced).not.toContain("tcp://whisper:10300");
		expect(
			step(wrapper).find('[data-kind="tts"] [data-test="replaced"]').exists(),
		).toBe(false);
	});

	it("does not say a module that is off uses the servers", async () => {
		const off = { ...SETTINGS, module: { enabled: false, running: false } };
		const { wrapper } = await mountSetup({
			"POST /speech/profile": { status: 200, body: plan({ tts: [] }) },
			"GET /speech": { status: 200, body: SPEECH },
			"GET /modules/core.stt.wyoming/settings": { status: 200, body: off },
			"PUT /modules/core.stt.wyoming/settings": { status: 200, body: off },
		});
		await step(wrapper).find('[data-test="look"]').trigger("click");
		await flushPromises();
		await step(wrapper).find('[data-test="use"]').trigger("click");
		await flushPromises();
		const saved = step(wrapper).findAll('[data-test="saved"]');
		expect(saved.map((s) => s.text())).toEqual([
			"Saved, for when the module is switched on.",
		]);
	});

	it("shows the core's errors and forgets a look when the answer changes", async () => {
		const { wrapper } = await mountSetup({
			"POST /speech/profile": {
				status: 422,
				body: {
					error: {
						code: "invalid_host",
						message: "Give the other computer's name or address.",
					},
				},
			},
		});
		await step(wrapper).find('[data-test="look"]').trigger("click");
		await flushPromises();
		expect(step(wrapper).text()).toContain(
			"Give the other computer's name or address.",
		);
		expect(step(wrapper).find('[data-test="plan"]').exists()).toBe(false);
	});
});
