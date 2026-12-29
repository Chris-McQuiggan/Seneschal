import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CharacterOut, PicturesOut } from "../src/api/types";
import { resetSession } from "../src/session";
import CharactersView from "../src/views/CharactersView.vue";
import { type Call, fakeCore, mountAt, SESSION } from "./helpers";

const ALPHA: CharacterOut = {
	character: { id: "alpha", name: "Alpha", port: 10700 },
	running: true,
	problem: null,
	ha_problems: [],
	renamed: false,
	portrait: true,
};
const PATH = "/characters/alpha/portraits";

function listed(...present: string[]): PicturesOut {
	const states = ["idle", "listening", "thinking", "speaking"];
	const moods: [string, number][] = [
		["nod", 62],
		["smile", 1],
	];
	const others = present.filter(
		(n) => !states.includes(n) && !moods.some(([m]) => m === n),
	);
	return {
		most: 3,
		pictures: [
			...states.map((name) => ({ name, state: true, lines: 0 })),
			...moods.map(([name, lines]) => ({ name, state: false, lines })),
			...others.map((name) => ({ name, state: false, lines: 0 })),
		].map((p) => ({ ...p, present: present.includes(p.name) })),
	};
}

function find(selector: string): HTMLElement {
	const found = document.querySelector<HTMLElement>(
		`.v-overlay__content ${selector}`,
	);
	if (!found) throw new Error(`nothing matches ${selector}`);
	return found;
}
const row = (name: string) => `[data-test="expression-${name}"]`;
const button = (name: string, what: "choose" | "remove") =>
	find(`${row(name)} [data-test="expression-${what}"]`) as HTMLButtonElement;

/** The character's page with its portrait's part open; the core has these pictures. */
async function open(
	present: string[],
	more: Parameters<typeof fakeCore>[0] = {},
	character = ALPHA,
) {
	const have = [...present];
	const calls = fakeCore({
		"GET /setup": { status: 200, body: { needs_account: false } },
		"GET /session": { status: 200, body: SESSION },
		"GET /characters": { status: 200, body: [character] },
		"GET /voices": { status: 200, body: { listed: false, voices: [] } },
		[`GET ${PATH}`]: () => ({ status: 200, body: listed(...have) }),
		"DELETE /characters/alpha/portrait": { status: 204 },
		[`PUT ${PATH}/smile`]: () => {
			have.push("smile");
			return { status: 204 };
		},
		[`PUT ${PATH}/grin`]: () => {
			have.push("grin");
			return { status: 204 };
		},
		[`DELETE ${PATH}/idle`]: () => {
			have.splice(have.indexOf("idle"), 1);
			return { status: 204 };
		},
		...more,
	});
	const { wrapper } = await mountAt("/characters", CharactersView);
	await wrapper.find('[data-test="edit"]').trigger("click");
	await flushPromises();
	find('[data-test="portrait-panel"] button').click();
	await flushPromises();
	return { calls, wrapper };
}

/** Chooses a file in the picker that a button opened. */
async function pick(wrapper: VueWrapper, head = "RIFF\0\0\0\0WEBP") {
	const input = find('[data-test="expression-file"]') as HTMLInputElement;
	const file = new File([head, "\0".repeat(8)], "x.webp", { type: "" });
	Object.defineProperty(input, "files", { value: [file], configurable: true });
	Object.defineProperty(input, "value", { value: "", writable: true });
	input.dispatchEvent(new Event("change"));
	await vi.waitFor(() =>
		expect(document.querySelector(".v-btn--loading")).toBeNull(),
	);
	await flushPromises();
	return wrapper;
}

const changes = (calls: Call[]) =>
	calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`);

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	resetSession();
});

describe("a character's expressions", () => {
	it("lists what it does, then the moods of its lines, with what is missing", async () => {
		await open(["idle"]);
		const text = (name: string) => find(row(name)).textContent;
		expect(text("listening")).toContain("Listening");
		expect(text("listening")).toContain("While it listens to someone.");
		expect(text("nod")).toContain("[nod]");
		expect(text("nod")).toContain("62 lines use it.");
		expect(text("smile")).toContain("1 line uses it.");
		expect(button("idle", "choose").textContent).toContain("Replace");
		expect(button("nod", "choose").textContent).toContain("Add a picture");
		expect(button("nod", "choose").getAttribute("aria-label")).toBe(
			"Add a picture for [nod]",
		);
		expect(
			document.querySelectorAll('[data-test="expression-preview"]'),
		).toHaveLength(1);
		expect(
			document.querySelector(`${row("nod")} [data-test="expression-remove"]`),
		).toBeNull();
	});

	it("adds a picture as soon as it is chosen, and shows it", async () => {
		const { calls, wrapper } = await open([]);
		button("smile", "choose").click();
		await pick(wrapper);
		expect(changes(calls)).toEqual([`PUT ${PATH}/smile`]);
		expect(
			find(`${row("smile")} [data-test="expression-preview"]`),
		).toBeTruthy();
	});

	it("removes one after asking", async () => {
		const answers = [false, true];
		const asked: string[] = [];
		vi.stubGlobal("confirm", (question: string) => {
			asked.push(question);
			return answers.shift();
		});
		const { calls } = await open(["idle"]);
		button("idle", "remove").click();
		await flushPromises();
		expect(changes(calls)).toEqual([]);
		button("idle", "remove").click();
		await flushPromises();
		expect(asked[0]).toBe("Remove the picture for Idle?");
		expect(changes(calls)).toEqual([`DELETE ${PATH}/idle`]);
		expect(
			document.querySelector('[data-test="expression-preview"]'),
		).toBeNull();
	});

	it("takes any other mood by its name", async () => {
		const { calls, wrapper } = await open([]);
		const field = find('[data-test="expression-name"] input');
		const type = async (text: string) => {
			(field as HTMLInputElement).value = text;
			field.dispatchEvent(new Event("input"));
			await flushPromises();
		};
		const add = find('[data-test="expression-another"]') as HTMLButtonElement;
		expect(add.disabled).toBe(true);
		await type("Big grin");
		expect(document.body.textContent).toContain("Use small letters");
		expect(add.disabled).toBe(true);
		await type(" grin ");
		expect(add.disabled).toBe(false);
		find('[data-test="expressions"] form').dispatchEvent(
			new Event("submit", { cancelable: true }),
		);
		await pick(wrapper);
		expect(changes(calls)).toEqual([`PUT ${PATH}/grin`]);
		expect(find(row("grin")).textContent).toContain("No line uses it.");
		expect((field as HTMLInputElement).value).toBe("");
	});

	it("says when a character has as many as it can", async () => {
		await open(["idle", "nod", "grin"]);
		expect(find('[data-test="expressions-full"]').textContent).toContain(
			"The character has 3 expressions",
		);
		expect(button("smile", "choose").disabled).toBe(true);
		expect(button("nod", "choose").disabled).toBe(false);
	});

	it("says why a picture was not taken", async () => {
		const { calls, wrapper } = await open([], {
			[`PUT ${PATH}/smile`]: {
				status: 422,
				body: { error: { code: "invalid_portrait", message: "Not WebP." } },
			},
		});
		button("smile", "choose").click();
		await pick(wrapper);
		expect(find('[data-test="expressions-error"]').textContent).toContain(
			"Not WebP.",
		);
		await pick(wrapper, "GIF89a");
		expect(find('[data-test="expressions-error"]').textContent).toContain(
			"could not be read as an image",
		);
		expect(changes(calls)).toEqual([`PUT ${PATH}/smile`]);
	});

	it("needs the portrait, which takes them with it", async () => {
		const asked: string[] = [];
		vi.stubGlobal("confirm", (question: string) => {
			asked.push(question);
			return true;
		});
		const { calls } = await open(["idle"]);
		find('[data-test="portrait-remove"]').click();
		await flushPromises();
		expect(asked).toEqual([
			"Remove Alpha's portrait? Its expressions are shown in place of it, so they go too.",
		]);
		expect(changes(calls)).toEqual(["DELETE /characters/alpha/portrait"]);
		expect(document.querySelector('[data-test="expressions"]')).toBeNull();
		expect(find('[data-test="expressions-later"]').textContent).toContain(
			"saved with a portrait",
		);
	});
});
