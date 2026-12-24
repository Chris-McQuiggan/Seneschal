import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VFileInput } from "vuetify/components";
import type { CharacterOut } from "../src/api/types";
import {
	imaging,
	PORTRAIT_MAX,
	PortraitError,
	toPortrait,
} from "../src/portrait";
import { resetSession } from "../src/session";
import CharactersView from "../src/views/CharactersView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};

const ALPHA: CharacterOut = {
	character: { id: "alpha", name: "Alpha", port: 10700 },
	running: true,
	problem: null,
	ha_problems: [],
	renamed: false,
	portrait: false,
};

function webp(size = 32): File {
	const bytes = new Uint8Array(size);
	bytes.set(new TextEncoder().encode("RIFF"), 0);
	bytes.set(new TextEncoder().encode("WEBP"), 8);
	return new File([bytes], "alpha.webp", { type: "" });
}

function image(head: number[], size = 32): File {
	const bytes = new Uint8Array(size);
	bytes.set(head, 0);
	return new File([bytes], "alpha", { type: "" });
}
const PNG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
const JPEG = [0xff, 0xd8, 0xff, 0xe0];

function made(size: number, type = "image/webp"): Blob {
	return new Blob([new Uint8Array(size)], { type });
}

async function chooseForNew(more = {}) {
	const calls = fakeCore({
		...SIGNED_IN,
		"GET /characters": { status: 200, body: [] },
		"GET /voices": { status: 200, body: { listed: false, voices: [] } },
		"POST /characters": { status: 201, body: ALPHA },
		"PUT /characters/alpha": { status: 200, body: ALPHA },
		"PUT /characters/alpha/portrait": { status: 204 },
		...more,
	});
	const { wrapper } = await mountAt("/characters", CharactersView);
	await wrapper.find('[data-test="add"]').trigger("click");
	await flushPromises();
	inDialog('[data-test="portrait-panel"] button').click();
	await flushPromises();
	wrapper.findComponent(VFileInput).vm.$emit("update:modelValue", webp());
	await vi.waitFor(() =>
		expect(
			document.querySelector('[data-test="portrait-preview"]'),
		).not.toBeNull(),
	);
	return { calls, wrapper };
}

const sent = (calls: { method: string; path: string }[]) =>
	calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`);

function inDialog(selector: string): HTMLElement {
	const found = document.querySelector<HTMLElement>(
		`.v-overlay__content ${selector}`,
	);
	if (!found) throw new Error(`nothing matches ${selector}`);
	return found;
}

async function openPortrait(character: CharacterOut, more = {}) {
	const calls = fakeCore({
		...SIGNED_IN,
		"GET /characters": { status: 200, body: [character] },
		"GET /voices": { status: 200, body: { listed: false, voices: [] } },
		"PUT /characters/alpha/portrait": { status: 204 },
		"DELETE /characters/alpha/portrait": { status: 204 },
		...more,
	});
	const { wrapper } = await mountAt("/characters", CharactersView);
	await wrapper.find('[data-test="edit"]').trigger("click");
	await flushPromises();
	inDialog('[data-test="portrait-panel"] button').click();
	await flushPromises();
	const input = wrapper.findComponent(VFileInput);
	return { calls, wrapper, input };
}

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	resetSession();
});

describe("a character's portrait", () => {
	it("uploads a WebP file as image/webp and shows it", async () => {
		const { calls, wrapper, input } = await openPortrait(ALPHA);
		expect(document.querySelector('[data-test="portrait-preview"]')).toBeNull();
		input.vm.$emit("update:modelValue", webp());
		await flushPromises();
		await vi.waitFor(() =>
			expect(calls.some((c) => c.method === "PUT")).toBe(true),
		);
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.path).toBe("/characters/alpha/portrait");
		expect(put?.headers["Content-Type"]).toBe("image/webp");
		await flushPromises();
		expect(inDialog('[data-test="portrait-preview"]')).toBeTruthy();
		expect(wrapper.find('[data-test="portrait"]').exists()).toBe(true);
	});

	it("converts a PNG before sending it", async () => {
		vi.spyOn(imaging, "encode").mockResolvedValue(made(10));
		const { calls, input } = await openPortrait(ALPHA);
		input.vm.$emit("update:modelValue", image(PNG));
		await vi.waitFor(() =>
			expect(sent(calls)).toEqual(["PUT /characters/alpha/portrait"]),
		);
	});

	it("refuses what is not an image without sending it", async () => {
		const { calls, input } = await openPortrait(ALPHA);
		input.vm.$emit("update:modelValue", [image([0x47, 0x49, 0x46])]);
		await vi.waitFor(() =>
			expect(document.body.textContent).toContain("could not be read"),
		);
		expect(sent(calls)).toEqual([]);
	});

	it("is chosen while adding a character and sent once it is saved", async () => {
		const { calls } = await chooseForNew();
		expect(sent(calls)).toEqual([]);
		inDialog('[data-test="save"]').click();
		await flushPromises();
		expect(sent(calls)).toEqual([
			"POST /characters",
			"PUT /characters/alpha/portrait",
		]);
	});

	it("can be taken back before the character is saved", async () => {
		const { calls } = await chooseForNew();
		inDialog('[data-test="portrait-remove"]').click();
		await flushPromises();
		expect(document.querySelector('[data-test="portrait-preview"]')).toBeNull();
		inDialog('[data-test="save"]').click();
		await flushPromises();
		expect(sent(calls)).toEqual(["POST /characters"]);
	});

	it("never adds the character twice when only its portrait failed", async () => {
		const answers = [500, 204];
		const { calls } = await chooseForNew({
			"PUT /characters/alpha/portrait": () => ({
				status: answers.shift() ?? 204,
				body: { error: { code: "internal", message: "Disk full." } },
			}),
		});
		inDialog('[data-test="save"]').click();
		await flushPromises();
		expect(document.body.textContent).toContain(
			"The character was saved, but its portrait was not: Disk full.",
		);
		inDialog('[data-test="save"]').click();
		await flushPromises();
		expect(sent(calls)).toEqual([
			"POST /characters",
			"PUT /characters/alpha/portrait",
			"PUT /characters/alpha",
			"PUT /characters/alpha/portrait",
		]);
	});

	it("shows the core's refusal", async () => {
		const { input } = await openPortrait(ALPHA, {
			"PUT /characters/alpha/portrait": {
				status: 422,
				body: {
					error: { code: "invalid_portrait", message: "Not a portrait." },
				},
			},
		});
		input.vm.$emit("update:modelValue", webp());
		await vi.waitFor(() =>
			expect(document.body.textContent).toContain("Not a portrait."),
		);
	});

	it("removes a portrait after asking", async () => {
		const answers = [false, true];
		vi.stubGlobal("confirm", () => answers.shift());
		const { calls, wrapper } = await openPortrait({ ...ALPHA, portrait: true });
		expect(inDialog('[data-test="portrait-preview"]')).toBeTruthy();
		inDialog('[data-test="portrait-remove"]').click();
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(false);
		inDialog('[data-test="portrait-remove"]').click();
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(document.querySelector('[data-test="portrait-preview"]')).toBeNull();
		expect(wrapper.find('[data-test="portrait"]').exists()).toBe(false);
	});
});

describe("making a portrait", () => {
	const problem = async (file: Blob) =>
		toPortrait(file).then(
			() => null,
			(err: unknown) => (err as PortraitError).problem,
		);

	it("sends a small WebP as it is", async () => {
		const encode = vi.spyOn(imaging, "encode");
		const portrait = await toPortrait(webp());
		expect(portrait.type).toBe("image/webp");
		expect(portrait.size).toBe(32);
		expect(encode).not.toHaveBeenCalled();
	});

	it("converts JPEG, PNG and large WebP files, smaller until they fit", async () => {
		const encode = vi
			.spyOn(imaging, "encode")
			.mockImplementation(async (_image, _side, quality) =>
				made(quality > 0.8 ? PORTRAIT_MAX + 1 : 10),
			);
		for (const file of [image(JPEG), image(PNG), webp(PORTRAIT_MAX + 1)]) {
			encode.mockClear();
			expect((await toPortrait(file)).size).toBe(10);
			expect(encode).toHaveBeenCalledTimes(2);
		}
	});

	it("says why an image cannot be a portrait", async () => {
		const encode = vi.spyOn(imaging, "encode");
		encode.mockResolvedValue(made(10, "image/png")); // as Safari does
		expect(await problem(image(JPEG))).toBe("noWebp");
		encode.mockResolvedValue(made(PORTRAIT_MAX + 1));
		expect(await problem(image(JPEG))).toBe("tooLarge");
		encode.mockRejectedValue(new Error("damaged"));
		expect(await problem(image(JPEG))).toBe("notImage");
		expect(await problem(image([1, 2, 3]))).toBe("notImage");
	});
});
