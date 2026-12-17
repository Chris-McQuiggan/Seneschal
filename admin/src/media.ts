/** Playing audio the core sent, such as a voice preview; a seam for tests. */
export const player = {
	async play(audio: Blob): Promise<void> {
		const url = URL.createObjectURL(audio);
		const element = new Audio(url);
		element.addEventListener("ended", () => URL.revokeObjectURL(url));
		await element.play();
	},
};
