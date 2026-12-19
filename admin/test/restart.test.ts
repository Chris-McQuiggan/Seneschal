import { afterEach, describe, expect, it, vi } from "vitest";
import { restartCore } from "../src/restart";
import { fakeCore } from "./helpers";

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("restarting the core", () => {
	it("asks for a restart, waits for the core to answer, then reloads", async () => {
		let up = false;
		const calls = fakeCore({
			"POST /restart": { status: 202 },
			"GET /setup": () =>
				up
					? { status: 200, body: { needs_account: false } }
					: { status: 503, body: { error: { code: "down", message: "down" } } },
		});
		const reload = vi.fn();
		let waits = 0;
		const ok = await restartCore(async () => {
			waits += 1;
			if (waits === 3) up = true;
		}, reload);
		expect(ok).toBe(true);
		expect(calls[0]?.path).toBe("/restart");
		expect(reload).toHaveBeenCalledOnce();
	});

	it("gives up after its tries", async () => {
		fakeCore({ "POST /restart": { status: 202 } });
		const reload = vi.fn();
		expect(await restartCore(async () => {}, reload, 2)).toBe(false);
		expect(reload).not.toHaveBeenCalled();
	});
});
