import { mount, flushPromises } from "@vue/test-utils";
import type { Component } from "vue";
import { createMemoryHistory } from "vue-router";
import { vi } from "vitest";
import { makeI18n } from "../src/i18n";
import { makeVuetify } from "../src/plugins/vuetify";
import { makeRouter } from "../src/router";

export interface Call {
	method: string;
	path: string;
	headers: Record<string, string>;
	body: unknown;
}

type Answer =
	| { status: number; body?: unknown }
	| ((call: Call) => { status: number; body?: unknown });

/** A fake core: answers `fetch` calls to the Admin API from a table keyed "METHOD /path". */
export function fakeCore(answers: Record<string, Answer>): Call[] {
	const calls: Call[] = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (url: string, init: RequestInit) => {
			const path = url.replace(/^\/api\/admin/, "");
			const call: Call = {
				method: init.method ?? "GET",
				path,
				headers: (init.headers ?? {}) as Record<string, string>,
				body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
			};
			calls.push(call);
			const entry = answers[`${call.method} ${path}`];
			const answer = typeof entry === "function" ? entry(call) : entry;
			const status = answer?.status ?? 404;
			const body =
				answer === undefined
					? { error: { code: "not_found", message: "No such Admin API path." } }
					: answer.body;
			return new Response(
				status === 204 || body === undefined ? null : JSON.stringify(body),
				{
					status,
					headers: { "Content-Type": "application/json" },
				},
			);
		}),
	);
	return calls;
}

export async function mountAt(path: string, component: Component) {
	const router = makeRouter(createMemoryHistory());
	await router.push(path);
	await router.isReady();
	const wrapper = mount(
		{ components: { Inner: component }, template: "<v-app><Inner /></v-app>" },
		{
			global: { plugins: [makeVuetify(), makeI18n(), router] },
			attachTo: document.body,
		},
	);
	await flushPromises();
	return { wrapper, router };
}

export const SESSION = {
	account: {
		id: 1,
		name: "admin",
		created_ms: 0,
		two_step: false,
		recovery_codes: 0,
	},
	csrf: "csrf-1",
};
