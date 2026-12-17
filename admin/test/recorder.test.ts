import { afterEach, describe, expect, it, vi } from "vitest";
import { MAX_SECONDS, RATE, record } from "../src/recorder";

class FakeRecorder extends EventTarget {
	state = "inactive";
	mimeType = "audio/webm";
	start(): void {
		this.state = "recording";
	}
	stop(): void {
		this.state = "inactive";
		const event = Object.assign(new Event("dataavailable"), {
			data: new Blob([new Uint8Array([1, 2, 3])]),
		});
		this.dispatchEvent(event);
		this.dispatchEvent(new Event("stop"));
	}
}

function stubAudio(duration: number, samples: number[]) {
	const tracks = [{ stop: vi.fn() }];
	const getUserMedia = vi.fn(async () => ({ getTracks: () => tracks }));
	const offline = vi.fn();
	const close = vi.fn(async () => undefined);
	vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
	vi.stubGlobal("MediaRecorder", FakeRecorder);
	vi.stubGlobal(
		"AudioContext",
		class {
			decodeAudioData = vi.fn(async () => ({ duration }));
			close = close;
		},
	);
	vi.stubGlobal(
		"OfflineAudioContext",
		class {
			destination = {};
			constructor(channels: number, length: number, rate: number) {
				offline(channels, length, rate);
			}
			createBufferSource() {
				return { buffer: null, connect: vi.fn(), start: vi.fn() };
			}
			async startRendering() {
				return { getChannelData: () => Float32Array.from(samples) };
			}
		},
	);
	return { tracks, getUserMedia, offline, close };
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("the enrolment recorder", () => {
	it("gives 16 kHz 16-bit mono PCM, clipped, and lets the microphone go", async () => {
		const audio = stubAudio(1.5, [0, 1, -1, 2, 0.5]);
		const recording = await record();
		const blob = await recording.stop();
		const view = new DataView(await blob.arrayBuffer());
		const values = [0, 1, 2, 3, 4].map((i) => view.getInt16(i * 2, true));
		expect(values).toEqual([0, 32767, -32767, 32767, 16384]);
		expect(blob.type).toBe("application/octet-stream");
		expect(audio.offline).toHaveBeenCalledWith(1, 1.5 * RATE, RATE);
		expect(audio.tracks[0]?.stop).toHaveBeenCalled();
		expect(audio.close).toHaveBeenCalled();
	});

	it("keeps no more than the longest recording the core takes", async () => {
		const audio = stubAudio(60, [0]);
		await (await record()).stop();
		expect(audio.offline).toHaveBeenCalledWith(1, MAX_SECONDS * RATE, RATE);
	});

	it("drops a cancelled recording", async () => {
		const audio = stubAudio(1, [0]);
		const recording = await record();
		recording.cancel();
		recording.cancel();
		expect(audio.tracks[0]?.stop).toHaveBeenCalledTimes(2);
	});
});
