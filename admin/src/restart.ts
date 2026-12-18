// Restarting the core from the panel, such as to finish a restore, then waiting for it to answer
// again before reloading the page.
import { api } from "./api/client";

export async function restartCore(
	wait: (ms: number) => Promise<void> = (ms) =>
		new Promise((resolve) => setTimeout(resolve, ms)),
	reload: () => void = () => window.location.reload(),
	tries = 60,
): Promise<boolean> {
	await api<null>("POST", "/restart");
	await wait(3000);
	for (let i = 0; i < tries; i++) {
		try {
			await api<unknown>("GET", "/setup");
			reload();
			return true;
		} catch {
			await wait(2000);
		}
	}
	return false;
}
