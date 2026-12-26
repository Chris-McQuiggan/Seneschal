// Restarting the core from the panel, such as to finish a restore, then waiting for it to answer
// again before reloading the page.
import { api } from "./api/client";
import type { SetupState } from "./api/types";

/** Which run of the core answers; undefined while none does. */
async function currentRun(): Promise<string | undefined> {
	try {
		return (await api<SetupState>("GET", "/setup")).run;
	} catch {
		return undefined;
	}
}

export async function restartCore(
	wait: (ms: number) => Promise<void> = (ms) =>
		new Promise((resolve) => setTimeout(resolve, ms)),
	reload: () => void = () => window.location.reload(),
	tries = 60,
): Promise<boolean> {
	const before = await currentRun();
	await api<null>("POST", "/restart");
	await wait(3000);
	for (let i = 0; i < tries; i++) {
		const now = await currentRun();
		// The core that is stopping still answers for a while.
		if (now !== undefined && now !== before) {
			reload();
			return true;
		}
		await wait(2000);
	}
	return false;
}
