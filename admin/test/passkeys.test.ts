// Passkeys (ADR-027) in the panel.
import { flushPromises } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fromBase64Url, toBase64Url } from "../src/passkeys";
import { loadSession, resetSession } from "../src/session";
import AccountsView from "../src/views/AccountsView.vue";
import SignInView from "../src/views/SignInView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const buffer = (text: string) =>
	new TextEncoder().encode(text).buffer as ArrayBuffer;
const setup = (passkeys: boolean) => ({
	status: 200,
	body: { needs_account: false, passkeys },
});
const signedOut = {
	status: 401,
	body: { error: { code: "signed_out", message: "Sign in first." } },
};
const PHONE = {
	id: 7,
	name: "Phone",
	host: "panel.example",
	created_ms: 0,
	last_used_ms: null,
};

/** A browser that can use passkeys, answering with these. */
function browser(credentials: object, secure = true): void {
	vi.stubGlobal("isSecureContext", secure);
	vi.stubGlobal("PublicKeyCredential", class {});
	Object.defineProperty(navigator, "credentials", {
		value: credentials,
		configurable: true,
	});
}

async function enter(values: Record<string, string>): Promise<void> {
	for (const [name, value] of Object.entries(values)) {
		const field = document.querySelector(
			`.v-dialog input[name="${name}"]`,
		) as HTMLInputElement;
		field.value = value;
		field.dispatchEvent(new Event("input"));
	}
	document.querySelector(".v-dialog form")!.dispatchEvent(new Event("submit"));
	await flushPromises();
}

beforeEach(() => {
	resetSession();
	document.body.innerHTML = "";
});

describe("passkeys", () => {
	it("converts WebAuthn's base64url both ways", () => {
		const bytes = Uint8Array.from([251, 255, 0, 62, 63]);
		expect(toBase64Url(bytes.buffer)).toBe("-_8APj8");
		expect(fromBase64Url("-_8APj8")).toEqual(bytes);
	});

	it("signs in with a passkey", async () => {
		const get = vi.fn().mockRejectedValueOnce(new DOMException("no"));
		get.mockResolvedValue({
			rawId: buffer("id"),
			response: {
				clientDataJSON: buffer("client"),
				authenticatorData: buffer("data"),
				signature: buffer("signature"),
			},
		});
		browser({ get });
		const calls = fakeCore({
			"GET /setup": setup(true),
			"GET /session": signedOut,
			"POST /session/passkey/begin": {
				status: 200,
				body: { options: { challenge: "AAEC", rpId: "panel.example" } },
			},
			"POST /session/passkey": { status: 200, body: SESSION },
		});
		const { wrapper, router } = await mountAt("/sign-in", SignInView);
		await wrapper.find("[data-test=passkey]").trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("No passkey was used.");
		await wrapper.find("[data-test=passkey]").trigger("click");
		await flushPromises();
		const asked = get.mock.lastCall![0].publicKey;
		expect(asked.challenge).toEqual(Uint8Array.from([0, 1, 2]));
		expect(asked.rpId).toBe("panel.example");
		expect(
			calls.find((c) => c.path === "/session/passkey")?.body,
		).toMatchObject({
			credential: {
				id: toBase64Url(buffer("id")),
				response: { signature: toBase64Url(buffer("signature")) },
			},
		});
		await vi.waitFor(() =>
			expect(router.currentRoute.value.name).not.toBe("sign-in"),
		);
	});

	it.each([
		["there is none for this host name", true, false],
		["the page is not secure", false, true],
	])("does not offer one when %s", async (_why, secure, some) => {
		browser({}, secure);
		fakeCore({ "GET /setup": setup(some), "GET /session": signedOut });
		const { wrapper } = await mountAt("/sign-in", SignInView);
		expect(wrapper.find("[data-test=passkey]").exists()).toBe(false);
	});

	it("adds one, says why not, and removes it", async () => {
		const create = vi
			.fn()
			.mockRejectedValueOnce(new DOMException("no", "NotAllowedError"))
			.mockRejectedValueOnce(new DOMException("no", "InvalidStateError"))
			.mockResolvedValue({
				rawId: buffer("new"),
				response: {
					clientDataJSON: buffer("client"),
					attestationObject: buffer("object"),
				},
			});
		browser({ create });
		let passkeys: (typeof PHONE)[] = [];
		const calls = fakeCore({
			"GET /setup": setup(false),
			"GET /session": { status: 200, body: SESSION },
			"GET /accounts": { status: 200, body: [SESSION.account] },
			"GET /account/passkeys": () => ({
				status: 200,
				body: { host: "panel.example", passkeys },
			}),
			"POST /account/passkeys/begin": {
				status: 200,
				body: {
					options: {
						challenge: "AAEC",
						user: { id: "AQ", name: "admin", displayName: "admin" },
						excludeCredentials: [{ id: "Ag", type: "public-key" }],
					},
				},
			},
			"POST /account/passkeys": () => {
				passkeys = [PHONE];
				return { status: 204 };
			},
			"POST /account/passkeys/7/remove": () => {
				passkeys = [];
				return { status: 204 };
			},
		});
		await loadSession();
		const { wrapper } = await mountAt("/accounts", AccountsView);
		expect(wrapper.text()).toContain("only when you open Seneschal at panel");
		await wrapper.find("[data-test=passkey-add]").trigger("click");
		await flushPromises();
		const values = { "passkey-label": "Phone", "current-password": "mine" };
		await enter(values);
		expect(document.body.textContent).toContain("certificate warning");
		await enter(values);
		expect(document.body.textContent).toContain("already has a passkey");
		await enter(values);
		expect(create.mock.lastCall![0].publicKey.excludeCredentials).toEqual([
			{ type: "public-key", id: Uint8Array.from([2]) },
		]);
		expect(
			calls.find((c) => c.path === "/account/passkeys" && c.method === "POST")
				?.body,
		).toMatchObject({
			name: "Phone",
			credential: { rawId: toBase64Url(buffer("new")) },
		});
		expect(wrapper.text()).toContain("Phone");

		await wrapper
			.find('[aria-label="Remove the passkey Phone"]')
			.trigger("click");
		await flushPromises();
		await enter({ "current-password": "mine" });
		expect(
			calls.find((c) => c.path === "/account/passkeys/7/remove")?.body,
		).toEqual({ password: "mine" });
		expect(wrapper.text()).not.toContain("Phone");
	});

	it("is not offered at an IP address", async () => {
		browser({});
		fakeCore({
			"GET /setup": setup(false),
			"GET /session": { status: 200, body: SESSION },
			"GET /accounts": { status: 200, body: [SESSION.account] },
			"GET /account/passkeys": {
				status: 200,
				body: { host: null, passkeys: [] },
			},
		});
		await loadSession();
		const { wrapper } = await mountAt("/accounts", AccountsView);
		expect(wrapper.find("[data-test=passkeys]").exists()).toBe(false);
	});
});
