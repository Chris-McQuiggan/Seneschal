// Debug capture (design 13): shared, because every page warns while it is on.
import { reactive, readonly } from "vue";
import { api } from "./api/client";
import type { CaptureSettings } from "./api/types";

const state = reactive<{ settings: CaptureSettings | null }>({
	settings: null,
});

export const capture = readonly(state);

export async function loadCapture(): Promise<void> {
	state.settings = await api<CaptureSettings>("GET", "/settings/capture");
}

export async function saveCapture(settings: CaptureSettings): Promise<void> {
	state.settings = await api<CaptureSettings>(
		"PUT",
		"/settings/capture",
		settings,
	);
}

/** On signing out, and for tests. */
export function forgetCapture(): void {
	state.settings = null;
}
