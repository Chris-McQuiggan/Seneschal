import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import BackupCard from "../src/components/BackupCard.vue";
import { resetSession } from "../src/session";
import { fakeCore, mountAt, SESSION } from "./helpers";

const SIGNED_IN = {
	"GET /setup": { status: 200, body: { needs_account: false } },
	"GET /session": { status: 200, body: SESSION },
};
const NONE = { pending: null, undo: null };
const MADE = { created_ms: 1_800_000_000_000, core_version: "0.1.0" };

beforeEach(() => {
	document.body.innerHTML = "";
	// Confirm everything but restarting now, which a test asks for on its own.
	vi.stubGlobal("confirm", (q: string) => !q.startsWith("Restart"));
});

afterEach(() => {
	resetSession();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("backup and restore", () => {
	it("downloads a backup only when the passphrase is long and repeated", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /backup/restore": { status: 200, body: NONE },
			"POST /backup": { status: 200, body: {} },
		});
		vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:x");
		vi.spyOn(URL, "revokeObjectURL").mockReturnValue();
		const { wrapper } = await mountAt("/general", BackupCard);
		const button = wrapper.find('[data-test="download-backup"]');
		await wrapper
			.find('[data-test="backup-passphrase"] input')
			.setValue("short");
		expect(button.attributes("disabled")).toBeDefined();
		await wrapper
			.find('[data-test="backup-passphrase"] input')
			.setValue("a long passphrase");
		await wrapper
			.find('[data-test="backup-repeat"] input')
			.setValue("a long passphrase");
		expect(button.attributes("disabled")).toBeUndefined();
		await button.trigger("click");
		await flushPromises();
		expect(calls.find((c) => c.path === "/backup")?.body).toEqual({
			passphrase: "a long passphrase",
			include_voice: false,
		});
		wrapper.unmount();
	});

	it("stages a restore as a form, then cancels it", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /backup/restore": { status: 200, body: NONE },
			"POST /backup/restore": {
				status: 200,
				body: { pending: MADE, undo: null },
			},
			"DELETE /backup/restore": { status: 200, body: NONE },
		});
		const { wrapper } = await mountAt("/general", BackupCard);
		const input = wrapper.find<HTMLInputElement>('[data-test="backup-file"]');
		Object.defineProperty(input.element, "files", {
			value: [new File(["PK"], "b.zip")],
			configurable: true,
		});
		await input.trigger("change");
		await wrapper
			.find('[data-test="restore-passphrase"] input')
			.setValue("a long passphrase");
		await wrapper.find('[data-test="restore-backup"]').trigger("click");
		await flushPromises();
		const sent = vi
			.mocked(fetch)
			.mock.calls.find(
				([url, init]) =>
					String(url).endsWith("/backup/restore") && init?.method === "POST",
			)?.[1];
		expect(sent?.body).toBeInstanceOf(FormData);
		expect((sent?.body as FormData).get("passphrase")).toBe(
			"a long passphrase",
		);
		expect(
			(sent?.headers as Record<string, string>)["Content-Type"],
		).toBeUndefined();
		expect(wrapper.find('[data-test="restart-now"]').exists()).toBe(true);
		await wrapper.find('[data-test="cancel-restore"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.method === "DELETE")).toBe(true);
		expect(wrapper.find('[data-test="restore-pending"]').exists()).toBe(false);
		wrapper.unmount();
	});

	it("offers to undo the last restore", async () => {
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /backup/restore": {
				status: 200,
				body: { pending: null, undo: MADE },
			},
			"POST /backup/undo": { status: 200, body: { pending: MADE, undo: null } },
		});
		const { wrapper } = await mountAt("/general", BackupCard);
		expect(wrapper.find('[data-test="undo-available"]').exists()).toBe(true);
		await wrapper.find('[data-test="undo-restore"]').trigger("click");
		await flushPromises();
		expect(calls.some((c) => c.path === "/backup/undo")).toBe(true);
		expect(wrapper.find('[data-test="restore-pending"]').exists()).toBe(true);
		wrapper.unmount();
	});

	it("does not offer to restart into an earlier restore when one fails", async () => {
		const confirm = vi.fn((_question?: string) => true);
		vi.stubGlobal("confirm", confirm);
		const calls = fakeCore({
			...SIGNED_IN,
			"GET /backup/restore": {
				status: 200,
				body: { pending: MADE, undo: null },
			},
			"POST /backup/restore": {
				status: 422,
				body: { error: { code: "x", message: "Wrong passphrase." } },
			},
		});
		const { wrapper } = await mountAt("/general", BackupCard);
		const input = wrapper.find<HTMLInputElement>('[data-test="backup-file"]');
		Object.defineProperty(input.element, "files", {
			value: [new File(["PK"], "b.zip")],
		});
		await input.trigger("change");
		await wrapper
			.find('[data-test="restore-passphrase"] input')
			.setValue("a long passphrase");
		await wrapper.find('[data-test="restore-backup"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("Wrong passphrase.");
		expect(confirm).toHaveBeenCalledOnce(); // whether to restore, and nothing more
		expect(calls.some((c) => c.path === "/restart")).toBe(false);
		wrapper.unmount();
	});
});
