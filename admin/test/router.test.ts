import { afterEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { browser } from "../src/navigate";
import { makeRouter, safeNext } from "../src/router";
import { resetSession, session, signOut } from "../src/session";
import { fakeCore, SESSION } from "./helpers";

afterEach(() => {
	vi.unstubAllGlobals();
	resetSession();
});

async function land(path: string) {
	const router = makeRouter(createMemoryHistory());
	await router.push(path);
	return router.currentRoute.value;
}

describe("the router's guard", () => {
	it("sends a fresh install to the first account", async () => {
		fakeCore({ "GET /setup": { status: 200, body: { needs_account: true } } });
		expect((await land("/accounts")).name).toBe("first-account");
		expect((await land("/first-account")).name).toBe("first-account");
	});

	it("asks to sign in and remembers where to go", async () => {
		fakeCore({
			"GET /setup": { status: 200, body: { needs_account: false } },
			"GET /session": {
				status: 401,
				body: { error: { code: "signed_out", message: "x" } },
			},
		});
		const route = await land("/audit");
		expect(route.name).toBe("sign-in");
		expect(route.query.next).toBe("/audit");
		expect((await land("/first-account")).name).toBe("sign-in");
		expect((await land("/")).query).toEqual({});
	});

	it("keeps a signed-in administrator off the public pages", async () => {
		fakeCore({
			"GET /setup": { status: 200, body: { needs_account: false } },
			"GET /session": { status: 200, body: SESSION },
			"DELETE /session": { status: 204 },
		});
		expect((await land("/sign-in")).name).toBe("overview");
		// The names that these pages had before.
		expect((await land("/general")).name).toBe("connection");
		expect((await land("/modules")).name).toBe("skills");
		expect((await land("/no/such/page")).name).toBe("overview");
		expect(session.account?.name).toBe("admin");
		await signOut();
		expect(session.account).toBeNull();
	});

	it("loads the panel afresh when an update has taken a page's file away", async () => {
		fakeCore({
			"GET /setup": { status: 200, body: { needs_account: false } },
			"GET /session": { status: 200, body: SESSION },
		});
		const go = vi.spyOn(browser, "go").mockReturnValue(undefined);
		vi.spyOn(console, "warn").mockReturnValue(undefined);
		const gone = () => Promise.reject(new TypeError("Failed to fetch"));
		const broken = () => {
			const router = makeRouter(createMemoryHistory());
			router.addRoute({ path: "/gone", component: gone });
			return router;
		};
		const open = broken();
		await open.push("/general");
		await open.push("/gone?a=1").catch(() => undefined);
		expect(go).toHaveBeenCalledExactlyOnceWith("/gone?a=1");
		// A page that fails when first loaded is not loaded over and over.
		await broken()
			.push("/gone")
			.catch(() => undefined);
		expect(go).toHaveBeenCalledOnce();
		vi.restoreAllMocks();
	});

	it("only follows paths inside the panel", () => {
		expect(safeNext("/accounts")).toBe("/accounts");
		expect(safeNext("//evil.example")).toBe("/");
		expect(safeNext("/\\evil.example")).toBe("/");
		expect(safeNext("https://evil.example")).toBe("/");
		expect(safeNext(["/a"])).toBe("/");
		expect(safeNext(undefined)).toBe("/");
	});
});
