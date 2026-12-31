import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../src/App.vue";
import AccountsView from "../src/views/AccountsView.vue";
import AuditView from "../src/views/AuditView.vue";
import FirstAccountView from "../src/views/FirstAccountView.vue";
import ConnectionView from "../src/views/ConnectionView.vue";
import OverviewView from "../src/views/OverviewView.vue";
import SignInView from "../src/views/SignInView.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const SIGNED_OUT = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": {
		status: 401,
		body: { error: { code: "signed_out", message: "x" } },
	},
};
const SETTINGS = {
	value: {
		ha_url: "http://ha.example:8123",
		allowed_hosts: [],
		announce: true,
		announce_addresses: [],
	},
	json_schema: {},
	ha_token_set: true,
	secrets_unlocked: true,
};

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.useRealTimers();
	resetSession();
});

async function fill(
	wrapper: Awaited<ReturnType<typeof mountAt>>["wrapper"],
	values: string[],
) {
	const inputs = wrapper.findAll("input");
	for (const [i, value] of values.entries()) await inputs[i]?.setValue(value);
}

describe("signing in", () => {
	it("creates the first account with the setup code", async () => {
		const calls = fakeCore({
			"GET /setup": { status: 200, body: { needs_account: true } },
			"POST /setup": { status: 200, body: SESSION },
		});
		const { wrapper, router } = await mountAt(
			"/first-account",
			FirstAccountView,
		);
		expect(wrapper.text()).toContain(
			"docker compose exec seneschal cat /data/admin-setup-code",
		);
		await fill(wrapper, ["abcd-efgh-jklm-npqr", "admin", "a long password"]);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({
			code: "abcd-efgh-jklm-npqr",
			name: "admin",
			password: "a long password",
		});
		expect(router.currentRoute.value.name).toBe("overview");
	});

	it("shows why a first account failed", async () => {
		fakeCore({
			"GET /setup": { status: 200, body: { needs_account: true } },
			"POST /setup": {
				status: 401,
				body: {
					error: {
						code: "setup_code_wrong",
						message: "That setup code is not right.",
					},
				},
			},
		});
		const { wrapper } = await mountAt("/first-account", FirstAccountView);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("That setup code is not right.");
	});

	it("signs in and goes where it was asked", async () => {
		const calls = fakeCore({
			...SIGNED_OUT,
			"POST /session": { status: 200, body: SESSION },
		});
		const { wrapper, router } = await mountAt(
			"/sign-in?next=/audit&changed=1",
			SignInView,
		);
		expect(wrapper.text()).toContain("Your password has changed");
		await fill(wrapper, ["admin", "a long password"]);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.at(-1)?.body).toEqual({
			name: "admin",
			password: "a long password",
		});
		expect(router.currentRoute.value.fullPath).toBe("/audit");
	});

	it("says when the name and password do not match", async () => {
		fakeCore({
			...SIGNED_OUT,
			"POST /session": {
				status: 401,
				body: {
					error: {
						code: "sign_in_failed",
						message: "That name and password do not match.",
					},
				},
			},
		});
		const { wrapper } = await mountAt("/sign-in", SignInView);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("do not match");
	});
});

describe("the pages", () => {
	it("lists health with its notices and refreshes", async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		let status = "degraded";
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /health": () => ({
				status: 200,
				body: {
					status,
					version: "0.0.0",
					components: {
						"core.tts.wyoming":
							status === "ok"
								? { state: "ok", reason: "" }
								: { state: "down", reason: "no server answers" },
						database: { state: "ok", reason: "" },
					},
					notices: ["A notice for the administrator."],
				},
			}),
		});
		const { wrapper } = await mountAt("/", OverviewView);
		expect(wrapper.text()).toContain("Speech output isn't working.");
		expect(wrapper.text()).toContain("No server answers.");
		expect(wrapper.text()).toContain("A notice for the administrator.");
		expect(wrapper.text()).not.toContain("core.tts.wyoming");
		await wrapper.get('[data-test="toggle-parts"]').trigger("click");
		expect(wrapper.findAll('[data-test="part"]')[0]?.text()).toContain(
			"core.tts.wyoming",
		);
		status = "ok";
		await vi.advanceTimersByTimeAsync(10_000);
		await flushPromises();
		expect(calls.filter((c) => c.path === "/health")).toHaveLength(2);
		expect(wrapper.text()).toContain("Everything is working");
		wrapper.unmount();
	});

	it("shows a health error", async () => {
		fakeCore({ ...SIGNED_IN, "GET /health": { status: 500 } });
		const { wrapper } = await mountAt("/", OverviewView);
		expect(wrapper.find(".v-alert").exists()).toBe(true);
		wrapper.unmount();
	});

	it("saves general settings, replacing or removing the token", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /settings/core": { status: 200, body: SETTINGS },
			"GET /tls": {
				status: 200,
				body: { fingerprint: "AB:CD", self_signed: true },
			},
			"PUT /settings/core": (call) => ({
				status: 200,
				body: { ...SETTINGS, value: (call.body as { value: unknown }).value },
			}),
		});
		const { wrapper } = await mountAt("/connection", ConnectionView);
		expect(wrapper.text()).toContain("A token is stored");
		expect(wrapper.text()).toContain("AB:CD");
		const inputs = wrapper.findAll("input");
		await inputs[0]?.setValue("http://ha2.example:8123");
		await wrapper.find('input[type="password"]').setValue(" new-token ");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		const put = calls.find((c) => c.method === "PUT");
		expect(put?.body).toMatchObject({
			value: { ha_url: "http://ha2.example:8123" },
			ha_token: "new-token",
		});
		expect(wrapper.text()).toContain("Saved.");

		await wrapper.find('input[type="checkbox"]').setValue(true);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(calls.filter((c) => c.method === "PUT").at(-1)?.body).toMatchObject({
			ha_token: "",
		});
	});

	it("says when secrets are locked and when saving fails", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /settings/core": {
				status: 200,
				body: { ...SETTINGS, secrets_unlocked: false, ha_token_set: false },
			},
			"GET /tls": {
				status: 200,
				body: { fingerprint: "AB:CD", self_signed: false },
			},
			"PUT /settings/core": {
				status: 422,
				body: {
					error: { code: "invalid", message: "1 problems in the request." },
				},
			},
		});
		const { wrapper } = await mountAt("/connection", ConnectionView);
		expect(wrapper.text()).toContain("Secrets are locked");
		expect(wrapper.text()).toContain(
			"A certificate configured for this install.",
		);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("1 problems in the request.");
	});

	it("manages accounts and the administrator's own password", async () => {
		vi.stubGlobal("confirm", () => true);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /accounts": {
				status: 200,
				body: [
					SESSION.account,
					{ id: 2, name: "Robin", created_ms: 1_800_000_000_000 },
				],
			},
			"POST /accounts": {
				status: 201,
				body: { id: 3, name: "Sam", created_ms: 0 },
			},
			"DELETE /accounts/2": { status: 204 },
			"POST /account/password": { status: 204 },
		});
		const { wrapper, router } = await mountAt("/accounts", AccountsView);
		expect(wrapper.text()).toContain("Robin");
		expect(wrapper.text()).toContain("you");
		await wrapper.find('button[aria-label="Delete"]').trigger("click");
		await flushPromises();
		expect(
			calls.some((c) => c.method === "DELETE" && c.path === "/accounts/2"),
		).toBe(true);

		const [add, change] = wrapper
			.findAll(".v-btn")
			.filter((b) => !b.attributes("aria-label"));
		await add?.trigger("click");
		await flushPromises();
		let dialog = document.querySelector(".v-dialog form") as HTMLFormElement;
		const fields = dialog.querySelectorAll("input");
		fields[0]!.value = "Sam";
		fields[0]!.dispatchEvent(new Event("input"));
		fields[1]!.value = "a long password";
		fields[1]!.dispatchEvent(new Event("input"));
		dialog.dispatchEvent(new Event("submit"));
		await flushPromises();
		expect(
			calls.find((c) => c.method === "POST" && c.path === "/accounts")?.body,
		).toEqual({
			name: "Sam",
			password: "a long password",
		});

		await change?.trigger("click");
		await flushPromises();
		dialog = [...document.querySelectorAll(".v-dialog form")].at(
			-1,
		) as HTMLFormElement;
		dialog.dispatchEvent(new Event("submit"));
		await flushPromises();
		expect(calls.some((c) => c.path === "/account/password")).toBe(true);
		expect(router.currentRoute.value.name).toBe("sign-in");
	});

	it("opens the password change for password managers", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /accounts": { status: 200, body: [SESSION.account] },
		});
		const { router } = await mountAt(
			"/accounts?change-password=1",
			AccountsView,
		);
		await flushPromises();
		expect(router.currentRoute.value.fullPath).toBe("/accounts");
		const form = document.querySelector(".v-dialog form") as HTMLFormElement;
		const fields = [...form.querySelectorAll("input")].map((i) => [
			i.name,
			i.autocomplete,
			i.getAttribute("passwordrules"),
			i.readOnly,
			i.value,
		]);
		expect(fields).toEqual([
			["username", "username", null, true, SESSION.account.name],
			["current-password", "current-password", null, false, ""],
			["new-password", "new-password", "minlength: 12;", false, ""],
		]);
	});

	it("marks the sign-in form for password managers", async () => {
		fakeCore(SIGNED_OUT);
		const { wrapper } = await mountAt("/sign-in", SignInView);
		expect(
			wrapper
				.findAll("input")
				.map((i) => [i.attributes("name"), i.attributes("autocomplete")]),
		).toEqual([
			["username", "username"],
			["password", "current-password"],
		]);
	});

	it("shows account errors", async () => {
		vi.stubGlobal("confirm", () => false);
		fakeCore({
			...SIGNED_IN,
			"GET /accounts": { status: 500 },
		});
		const { wrapper } = await mountAt("/accounts", AccountsView);
		expect(wrapper.find(".v-alert").exists()).toBe(true);
	});

	it("lists the audit log", async () => {
		fakeCore({
			...SIGNED_IN,
			"GET /audit?limit=500": {
				status: 200,
				body: [
					{
						at_ms: 1_800_000_000_000,
						actor: "admin",
						action: "settings.set",
						detail: { key: "core" },
					},
					{
						at_ms: 1_800_000_000_001,
						actor: "admin",
						action: "x",
						detail: { n: 1 },
					},
				],
			},
		});
		const { wrapper } = await mountAt("/audit", AuditView);
		expect(wrapper.text()).toContain("settings.set");
		expect(wrapper.text()).toContain("key: core");
		expect(wrapper.text()).toContain("n: 1");
	});

	it("shows the shell and signs out", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /health": {
				status: 200,
				body: { status: "ok", version: "0", components: {}, notices: [] },
			},
			"DELETE /session": { status: 204 },
		});
		const { wrapper, router } = await mountAt("/", App);
		expect(wrapper.text()).toContain("Seneschal");
		expect(wrapper.text()).toContain("admin");
		const out = wrapper
			.findAll(".v-btn")
			.find((b) => b.text().includes("Sign out"));
		await out?.trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(router.currentRoute.value.name).toBe("sign-in");
	});
});
