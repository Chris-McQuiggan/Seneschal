// Making a character's portrait from the image an administrator chose. The core keeps WebP of at
// most 1 MiB, so a JPEG, a PNG or a larger WebP is shrunk and converted here before it is sent.
import { api } from "./api/client";

/** The largest portrait the core keeps (`PORTRAIT_MAX`). */
export const PORTRAIT_MAX = 1024 * 1024;
/** The longest side of a converted portrait, in pixels. */
const SIDE_MAX = 1024;
/** WebP qualities tried in turn, until the portrait is small enough. */
const QUALITIES = [0.9, 0.75, 0.5];

/** Why an image cannot become a portrait; each is a message under `portrait`. */
export type PortraitProblem = "notImage" | "noWebp" | "tooLarge";

export class PortraitError extends Error {
	constructor(readonly problem: PortraitProblem) {
		super(problem);
		this.name = "PortraitError";
	}
}

/** Drawing and encoding, by the browser; a seam for tests. */
export const imaging = {
	/** The image, upright, within `side` pixels, as WebP; another type if the browser cannot
	 * write WebP (Safari gives a PNG). */
	async encode(image: Blob, side: number, quality: number): Promise<Blob> {
		const bitmap = await createImageBitmap(image);
		try {
			const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height));
			const canvas = document.createElement("canvas");
			canvas.width = Math.max(1, Math.round(bitmap.width * scale));
			canvas.height = Math.max(1, Math.round(bitmap.height * scale));
			const context = canvas.getContext("2d");
			if (!context) throw new PortraitError("notImage");
			context.imageSmoothingQuality = "high";
			context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
			const blob = await new Promise<Blob | null>((resolve) =>
				canvas.toBlob(resolve, "image/webp", quality),
			);
			if (!blob) throw new PortraitError("notImage");
			return blob;
		} finally {
			bitmap.close();
		}
	},
};

/** The image's type by its first bytes, whatever its name or the browser says. */
async function kind(file: Blob): Promise<"webp" | "jpeg" | "png" | null> {
	const head = new Uint8Array(await file.slice(0, 12).arrayBuffer());
	const text = String.fromCharCode(...head);
	if (text.startsWith("RIFF") && text.slice(8, 12) === "WEBP") return "webp";
	if (text.startsWith("\x89PNG\r\n\x1a\n")) return "png";
	return text.startsWith("\xff\xd8\xff") ? "jpeg" : null;
}

/** The portrait to send for a chosen image; throws PortraitError if there can be none. */
export async function toPortrait(file: Blob): Promise<Blob> {
	const found = await kind(file);
	if (!found) throw new PortraitError("notImage");
	if (found === "webp" && file.size <= PORTRAIT_MAX) {
		return new Blob([await file.arrayBuffer()], { type: "image/webp" });
	}
	for (const quality of QUALITIES) {
		let made: Blob;
		try {
			made = await imaging.encode(file, SIDE_MAX, quality);
		} catch {
			throw new PortraitError("notImage"); // damaged, whatever its first bytes say
		}
		if (made.type !== "image/webp") throw new PortraitError("noWebp");
		if (made.size <= PORTRAIT_MAX) return made;
	}
	throw new PortraitError("tooLarge");
}

/** What the core takes as the name of a picture besides the portrait (`PORTRAIT_NAME`). */
export const PICTURE_NAME = /^[a-z][a-z0-9_-]{0,31}$/;
/** What the assistant can be doing; any other picture is of a mood. */
const STATES: readonly string[] = ["idle", "listening", "thinking", "speaking"];

/** A picture's name as the page shows it: a state in words, or a mood as it is written in a line. */
export function pictureName(t: (key: string) => string, name: string): string {
	return STATES.includes(name) ? t(`expressions.states.${name}`) : `[${name}]`;
}

/** The path of a character's portrait, of its picture with a `name`, or with "" of their list. */
export function portraitPath(characterId: string, name?: string): string {
	const character = `/characters/${encodeURIComponent(characterId)}`;
	if (name === undefined) return `${character}/portrait`;
	return `${character}/portraits${name && `/${encodeURIComponent(name)}`}`;
}

export async function uploadPortrait(
	characterId: string,
	portrait: Blob,
	name?: string,
): Promise<void> {
	await api<void>("PUT", portraitPath(characterId, name), portrait);
}
