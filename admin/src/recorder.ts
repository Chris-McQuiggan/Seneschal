// Records one enrolment sentence from the browser's microphone and hands it over as 16 kHz,
// 16-bit mono PCM, the form the core sends to the speaker ID service. The browser decodes and
// resamples its own recording, so the core needs no audio decoder. Nothing is kept here once
// the recording has been sent.

export const RATE = 16000;
/** The longest recording the core accepts, in seconds. */
export const MAX_SECONDS = 20;

export interface Recording {
	/** Stops recording and gives the audio as 16-bit little-endian PCM at `RATE`. */
	stop(): Promise<Blob>;
	/** Stops recording and drops the audio. */
	cancel(): void;
}

function toPcm(samples: Float32Array): Blob {
	const out = new DataView(new ArrayBuffer(samples.length * 2));
	samples.forEach((s, i) => {
		const clipped = Math.max(-1, Math.min(1, s));
		out.setInt16(i * 2, Math.round(clipped * 0x7fff), true);
	});
	return new Blob([out.buffer], { type: "application/octet-stream" });
}

async function decode(blob: Blob): Promise<Blob> {
	const context = new AudioContext();
	try {
		const decoded = await context.decodeAudioData(await blob.arrayBuffer());
		const seconds = Math.min(decoded.duration, MAX_SECONDS);
		const offline = new OfflineAudioContext(1, Math.ceil(seconds * RATE), RATE);
		const source = offline.createBufferSource();
		source.buffer = decoded;
		source.connect(offline.destination);
		source.start();
		const mono = await offline.startRendering();
		return toPcm(mono.getChannelData(0));
	} finally {
		await context.close();
	}
}

/** Starts recording; rejects when there is no microphone or the person refuses it. */
export async function record(): Promise<Recording> {
	const stream = await navigator.mediaDevices.getUserMedia({
		audio: { channelCount: 1, echoCancellation: true, noiseSuppression: false },
	});
	const recorder = new MediaRecorder(stream);
	const chunks: Blob[] = [];
	recorder.addEventListener("dataavailable", (e) => chunks.push(e.data));
	const stopped = new Promise<void>((resolve) =>
		recorder.addEventListener("stop", () => resolve()),
	);
	const release = (): void => stream.getTracks().forEach((t) => t.stop());
	recorder.start();
	return {
		async stop() {
			recorder.stop();
			await stopped;
			release();
			return decode(new Blob(chunks, { type: recorder.mimeType }));
		},
		cancel() {
			if (recorder.state !== "inactive") recorder.stop();
			release();
			chunks.length = 0;
		},
	};
}
