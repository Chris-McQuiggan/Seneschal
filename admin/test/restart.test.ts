import { afterEach, describe, expect, it, vi } from "vitest";
import { restartCore } from "../src/restart";
import { fakeCore } from "./helpers";

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("restarting the core", () => {
	it("asks for a restart, waits for the core to answer, then reloads", async () => {
		let run: string | null = "one";
		const calls = fakeCore({
			"POST /restart": { status: 202 },
			"GET /setup": () =>
				run
					? { status: 200, body: { needs_account: false, run } }
					: { status: 503, body: { error: { code: "down", message: "down" } } },
		});
		const reload = vi.fn();
		let waits = 0;
		const ok = await restartCore(async () => {
			waits += 1;
			// Still the old core at first, then none, then the new one.
			if (waits === 2) run = null;
			if (waits === 4) run = "two";
		}, reload);
		expect(ok).toBe(true);
		expect(waits).toBe(4);
		expect(calls.map((c) => c.path)).toContain("/restart");
		expect(reload).toHaveBeenCalledOnce();
	});

	it.each([
		["never comes back", { status: 503, body: {} }],
		[
			"never stops",
			{ status: 200, body: { needs_account: false, run: "one" } },
		],
	])("gives up after its tries when the core %s", async (_name, answer) => {
		fakeCore({ "POST /restart": { status: 202 }, "GET /setup": answer });
		const reload = vi.fn();
		expect(await restartCore(async () => {}, reload, 2)).toBe(false);
		expect(reload).not.toHaveBeenCalled();
	});
});
