// Two-step sign-in (ADR-027) in the panel.
import { flushPromises } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { loadSession, resetSession } from "../src/session";
import AccountsView from "../src/views/AccountsView.vue";
import SignInView from "../src/views/SignInView.vue";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SETUP = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const failed = (status: number, code: string, message: string) => ({
	status,
	body: { error: { code, message } },
});

function field(name: string): HTMLInputElement {
	return document.querySelector(
		`.v-dialog input[name="${name}"]`,
	) as HTMLInputElement;
}

async function enter(name: string, value: string): Promise<void> {
	field(name).value = value;
	field(name).dispatchEvent(new Event("input"));
	document.querySelector(".v-dialog form")!.dispatchEvent(new Event("submit"));
	await flushPromises();
}

beforeEach(() => {
	resetSession();
	document.body.innerHTML = "";
});

describe("two-step sign-in", () => {
	it("asks for a code only when the account needs one", async () => {
		const calls = fakeCore({
			...SETUP,
			"GET /session": failed(401, "signed_out", "Sign in first."),
			"POST /session": ({ body }) => {
				const { code } = body as { code?: string };
				if (code === undefined) return failed(401, "code_needed", "Enter it.");
				if (code !== "123456") return failed(403, "code_wrong", "Not right.");
				return { status: 200, body: SESSION };
			},
		});
		const { wrapper, router } = await mountAt("/sign-in", SignInView);
		const input = (name: string) => wrapper.find(`input[name="${name}"]`);
		expect(input("one-time-code").exists()).toBe(false);
		await input("username").setValue("admin");
		await input("password").setValue("a long password");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.find(".v-alert").exists()).toBe(false);
		expect(input("one-time-code").attributes("autocomplete")).toBe(
			"one-time-code",
		);
		// Alone in its form, or password managers take it for a name (ADR-027).
		const codeForm = input("one-time-code").element.closest("form")!;
		expect(codeForm.querySelectorAll("input")).toHaveLength(1);
		await input("one-time-code").setValue("000000");
		await wrapper.findAll("form")[1]!.trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("Not right.");
		expect((input("one-time-code").element as HTMLInputElement).value).toBe("");
		await input("one-time-code").setValue("123456");
		await wrapper.findAll("form")[1]!.trigger("submit");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({
			name: "admin",
			password: "a long password",
			code: "123456",
		});
		await vi.waitFor(() =>
			expect(router.currentRoute.value.name).not.toBe("sign-in"),
		);
	});

	it("turns on with an authenticator app and shows the recovery codes", async () => {
		let account = SESSION.account;
		const calls = fakeCore({
			...SETUP,
			"GET /accounts": () => ({ status: 200, body: [account] }),
			"POST /account/authenticator": {
				status: 200,
				body: {
					secret: "ABCDEFGH",
					uri: "otpauth://totp/Seneschal:admin?secret=ABCDEFGH",
				},
			},
			"PUT /account/authenticator": ({ body }) => {
				if ((body as { code: string }).code !== "123456") {
					return failed(403, "code_wrong", "Check the clocks.");
				}
				account = { ...account, two_step: true, recovery_codes: 2 };
				return { status: 200, body: { codes: ["AAAA-BBBB", "CCCC-DDDD"] } };
			},
		});
		await loadSession();
		const { wrapper } = await mountAt("/accounts", AccountsView);
		await wrapper.find("[data-test=two-step-on]").trigger("click");
		await flushPromises();
		await enter("current-password", "a long password");
		expect(calls.at(-1)?.body).toEqual({ password: "a long password" });
		expect(document.querySelector("svg.qr path")!.getAttribute("d")).toMatch(
			/^M0 0h1v1h-1z/,
		);
		expect(document.querySelector("[data-test=setup-key]")!.textContent).toBe(
			"ABCD EFGH",
		);
		await enter("one-time-code", "000000");
		expect(document.body.textContent).toContain("Check the clocks.");
		await enter("one-time-code", "123456");
		expect(
			document.querySelector("[data-test=recovery-codes]")!.textContent,
		).toContain("CCCC-DDDD");
		(document.querySelector("[data-test=saved]") as HTMLElement).click();
		await flushPromises();
		expect(wrapper.text()).toContain("2 recovery codes left");
	});

	it("makes new recovery codes, and turns it off for either account", async () => {
		const calls = fakeCore({
			...SETUP,
			"GET /accounts": {
				status: 200,
				body: [
					{ ...SESSION.account, two_step: true, recovery_codes: 1 },
					{ ...SESSION.account, id: 2, name: "Robin", two_step: true },
				],
			},
			"POST /account/recovery-codes": {
				status: 200,
				body: { codes: ["EEEE-FFFF"] },
			},
			"POST /accounts/1/two-step-off": { status: 204 },
			"POST /accounts/2/two-step-off": { status: 204 },
		});
		await loadSession();
		const { wrapper } = await mountAt("/accounts", AccountsView);
		expect(wrapper.text()).toContain("1 recovery code left");
		await wrapper.find("[data-test=new-codes]").trigger("click");
		await flushPromises();
		await enter("current-password", "mine");
		expect(document.body.textContent).toContain("EEEE-FFFF");
		(document.querySelector("[data-test=saved]") as HTMLElement).click();
		await flushPromises();

		for (const [selector, id] of [
			["[data-test=two-step-off]", 1],
			['[aria-label="Turn off two-step sign-in for Robin"]', 2],
		] as const) {
			document.querySelectorAll(".v-overlay").forEach((o) => o.remove());
			await wrapper.find(selector).trigger("click");
			await flushPromises();
			await enter("current-password", "mine");
			const call = calls.find((c) => c.path === `/accounts/${id}/two-step-off`);
			expect(call?.body).toEqual({ password: "mine" });
		}
	});
});
