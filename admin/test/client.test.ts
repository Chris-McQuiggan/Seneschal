import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, setCsrf, whenSignedOut } from "../src/api/client";
import { fakeCore } from "./helpers";

afterEach(() => {
	vi.unstubAllGlobals();
	setCsrf("");
});

describe("api", () => {
	it("sends the CSRF token only on changes", async () => {
		const calls = fakeCore({
			"GET /health": { status: 200, body: { ok: true } },
			"PUT /settings/core": { status: 200, body: { ok: true } },
		});
		setCsrf("token-1");
		await api("GET", "/health");
		await api("PUT", "/settings/core", { value: {} });
		expect(calls[0]?.headers["X-CSRF-Token"]).toBeUndefined();
		expect(calls[1]?.headers["X-CSRF-Token"]).toBe("token-1");
		expect(calls[1]?.headers["Content-Type"]).toBe("application/json");
		expect(calls[1]?.body).toEqual({ value: {} });
	});

	it("turns errors into ApiError and reports a lost session", async () => {
		fakeCore({
			"GET /health": {
				status: 401,
				body: { error: { code: "signed_out", message: "Sign in first." } },
			},
			"POST /accounts": {
				status: 409,
				body: { error: { code: "name_taken", message: "Taken." } },
			},
			"DELETE /session": { status: 204 },
			"GET /broken": { status: 500 },
		});
		const lost = vi.fn();
		whenSignedOut(lost);
		await expect(api("GET", "/health")).rejects.toMatchObject({
			status: 401,
			code: "signed_out",
		});
		expect(lost).toHaveBeenCalledOnce();
		const error = await api("POST", "/accounts", {}).catch((e: unknown) => e);
		expect(error).toBeInstanceOf(ApiError);
		expect((error as ApiError).message).toBe("Taken.");
		expect(lost).toHaveBeenCalledOnce();
		await expect(api("DELETE", "/session")).resolves.toBeUndefined();
		await expect(api("GET", "/broken")).rejects.toMatchObject({
			code: "http_500",
		});
	});
});
