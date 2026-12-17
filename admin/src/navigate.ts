/** Leaving the panel for another site, such as Home Assistant's sign-in; a seam for tests. */
export const browser = {
	go(url: string): void {
		window.location.assign(url);
	},
};
