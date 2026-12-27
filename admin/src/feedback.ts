// How many reports of a wrong reply wait to be dealt with: shared, because the menu shows it.
import { reactive, readonly } from "vue";
import { api } from "./api/client";
import type { FeedbackCount } from "./api/types";

const state = reactive({ new: 0 });

export const feedback = readonly(state);

export function setNewFeedback(count: FeedbackCount): void {
	state.new = count.new;
}

export async function loadNewFeedback(): Promise<void> {
	setNewFeedback(await api<FeedbackCount>("GET", "/feedback/count"));
}
