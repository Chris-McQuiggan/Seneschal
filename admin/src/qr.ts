// A QR code encoder (ISO/IEC 18004) for the one short address the panel shows: byte mode, error
// correction level M, versions 1 to 10, which hold up to 213 bytes.

/** By version: error correction codewords in each block, then the data codewords of each block. */
const BLOCKS: readonly (readonly [number, readonly number[]])[] = [
	[10, [16]],
	[16, [28]],
	[26, [44]],
	[18, [32, 32]],
	[24, [43, 43]],
	[16, [27, 27, 27, 27]],
	[18, [31, 31, 31, 31]],
	[22, [38, 38, 39, 39]],
	[22, [36, 36, 36, 37, 37]],
	[26, [43, 43, 43, 43, 44]],
];
const ALIGNMENT: readonly (readonly number[])[] = [
	[],
	[6, 18],
	[6, 22],
	[6, 26],
	[6, 30],
	[6, 34],
	[6, 22, 38],
	[6, 24, 42],
	[6, 26, 46],
	[6, 28, 50],
];
const MASKS: readonly ((x: number, y: number) => boolean)[] = [
	(x, y) => (x + y) % 2 === 0,
	(_x, y) => y % 2 === 0,
	(x) => x % 3 === 0,
	(x, y) => (x + y) % 3 === 0,
	(x, y) => (Math.floor(y / 2) + Math.floor(x / 3)) % 2 === 0,
	(x, y) => ((x * y) % 2) + ((x * y) % 3) === 0,
	(x, y) => (((x * y) % 2) + ((x * y) % 3)) % 2 === 0,
	(x, y) => (((x + y) % 2) + ((x * y) % 3)) % 2 === 0,
];

/** Multiplies in GF(256) with the polynomial 0x11d. */
function times(a: number, b: number): number {
	let out = 0;
	for (let bit = 7; bit >= 0; bit--) {
		out = (out << 1) ^ ((out >> 7) * 0x11d);
		if ((b >> bit) & 1) out ^= a;
	}
	return out;
}

/** The Reed-Solomon error correction codewords of one block. */
function correction(data: readonly number[], count: number): number[] {
	const divisor: number[] = [...Array<number>(count - 1).fill(0), 1];
	let root = 1;
	for (let i = 0; i < count; i++) {
		for (let j = 0; j < count; j++) {
			divisor[j] = times(divisor[j]!, root) ^ (divisor[j + 1] ?? 0);
		}
		root = times(root, 2);
	}
	const rest = Array<number>(count).fill(0);
	for (const byte of data) {
		const factor = byte ^ rest.shift()!;
		rest.push(0);
		divisor.forEach((d, i) => (rest[i]! ^= times(d, factor)));
	}
	return rest;
}

/** The message's codewords, with padding and error correction, in the order they are drawn. */
function codewords(bytes: Uint8Array, version: number): number[] {
	const [ecc, sizes] = BLOCKS[version - 1]!;
	const capacity = sizes.reduce((a, b) => a + b, 0);
	const bits: number[] = [];
	const put = (value: number, length: number) => {
		for (let i = length - 1; i >= 0; i--) bits.push((value >> i) & 1);
	};
	put(4, 4);
	put(bytes.length, version < 10 ? 8 : 16);
	bytes.forEach((b) => put(b, 8));
	put(0, Math.min(4, capacity * 8 - bits.length));
	put(0, (8 - (bits.length % 8)) % 8);
	for (let pad = 0xec; bits.length < capacity * 8; pad ^= 0xec ^ 0x11) {
		put(pad, 8);
	}
	const data: number[] = [];
	for (let i = 0; i < bits.length; i += 8) {
		data.push(bits.slice(i, i + 8).reduce((a, b) => a * 2 + b, 0));
	}
	let start = 0;
	const blocks = sizes.map((size) => data.slice(start, (start += size)));
	const checks = blocks.map((block) => correction(block, ecc));
	const out: number[] = [];
	for (let i = 0; i < Math.max(...sizes); i++) {
		for (const block of blocks) if (i < block.length) out.push(block[i]!);
	}
	for (let i = 0; i < ecc; i++) for (const check of checks) out.push(check[i]!);
	return out;
}

/** `value` followed by the remainder of its division by `polynomial`, `count` bits long. */
function withCheckBits(value: number, polynomial: number, count: number) {
	let rest = value;
	for (let i = 0; i < count; i++) {
		rest = (rest << 1) ^ ((rest >> (count - 1)) * polynomial);
	}
	return (value << count) | rest;
}

class Grid {
	readonly size: number;
	readonly dark: boolean[][];
	/** The modules that are not data, which no mask changes. */
	private readonly fixed: boolean[][];
	private readonly version: number;

	constructor(version: number) {
		this.version = version;
		this.size = 17 + 4 * version;
		const rows = () =>
			Array.from({ length: this.size }, () =>
				Array<boolean>(this.size).fill(false),
			);
		this.dark = rows();
		this.fixed = rows();
		for (let i = 0; i < this.size; i++) {
			this.set(6, i, i % 2 === 0);
			this.set(i, 6, i % 2 === 0);
		}
		this.finder(3, 3);
		this.finder(this.size - 4, 3);
		this.finder(3, this.size - 4);
		this.alignment();
		this.versionBits();
		this.formatBits(0); // reserves their place; drawn again once the mask is chosen
	}

	private set(x: number, y: number, dark: boolean): void {
		this.dark[y]![x] = dark;
		this.fixed[y]![x] = true;
	}

	private finder(cx: number, cy: number): void {
		for (let dy = -4; dy <= 4; dy++) {
			for (let dx = -4; dx <= 4; dx++) {
				const [x, y] = [cx + dx, cy + dy];
				const ring = Math.max(Math.abs(dx), Math.abs(dy));
				if (x >= 0 && x < this.size && y >= 0 && y < this.size) {
					this.set(x, y, ring !== 2 && ring !== 4);
				}
			}
		}
	}

	private alignment(): void {
		const places = ALIGNMENT[this.version - 1]!;
		const last = this.size - 7;
		for (const cx of places) {
			for (const cy of places) {
				const corner =
					(cx === 6 && cy === 6) ||
					(cx === 6 && cy === last) ||
					(cx === last && cy === 6);
				if (corner) continue;
				for (let dy = -2; dy <= 2; dy++) {
					for (let dx = -2; dx <= 2; dx++) {
						const ring = Math.max(Math.abs(dx), Math.abs(dy));
						this.set(cx + dx, cy + dy, ring !== 1);
					}
				}
			}
		}
	}

	private versionBits(): void {
		if (this.version < 7) return;
		const bits = withCheckBits(this.version, 0x1f25, 12);
		for (let i = 0; i < 18; i++) {
			const [a, b] = [this.size - 11 + (i % 3), Math.floor(i / 3)];
			this.set(a, b, ((bits >> i) & 1) === 1);
			this.set(b, a, ((bits >> i) & 1) === 1);
		}
	}

	private formatBits(mask: number): void {
		// Level M is 0 in the two bits before the mask's three.
		const bits = withCheckBits(mask, 0x537, 10) ^ 0x5412;
		const bit = (i: number) => ((bits >> i) & 1) === 1;
		for (let i = 0; i <= 5; i++) this.set(8, i, bit(i));
		this.set(8, 7, bit(6));
		this.set(8, 8, bit(7));
		this.set(7, 8, bit(8));
		for (let i = 9; i < 15; i++) this.set(14 - i, 8, bit(i));
		for (let i = 0; i < 8; i++) this.set(this.size - 1 - i, 8, bit(i));
		for (let i = 8; i < 15; i++) this.set(8, this.size - 15 + i, bit(i));
		this.set(8, this.size - 8, true);
	}

	/** Draws the codewords in the zigzag from the bottom right. */
	fill(words: readonly number[]): void {
		let i = 0;
		for (let right = this.size - 1; right >= 1; right -= 2) {
			if (right === 6) right = 5; // the timing pattern's column
			for (let step = 0; step < this.size; step++) {
				const upward = ((right + 1) & 2) === 0;
				const y = upward ? this.size - 1 - step : step;
				for (const x of [right, right - 1]) {
					if (this.fixed[y]![x] || i >= words.length * 8) continue;
					this.dark[y]![x] = ((words[i >> 3]! >> (7 - (i & 7))) & 1) === 1;
					i++;
				}
			}
		}
	}

	/** Applies a mask, or takes it off again: doing it twice changes nothing. */
	mask(mask: number): void {
		const flips = MASKS[mask]!;
		for (let y = 0; y < this.size; y++) {
			for (let x = 0; x < this.size; x++) {
				if (!this.fixed[y]![x] && flips(x, y)) {
					this.dark[y]![x] = !this.dark[y]![x];
				}
			}
		}
		this.formatBits(mask);
	}

	/** How hard this is to scan, by the standard's four rules; lower is better. */
	penalty(): number {
		const row = (y: number) =>
			this.dark[y]!.map((d) => (d ? "1" : "0")).join("");
		const rows = this.dark.map((_, y) => row(y));
		const columns = this.dark.map((_, x) => rows.map((r) => r[x]).join(""));
		let score = 0;
		for (const line of [...rows, ...columns]) {
			for (const run of line.match(/0{5,}|1{5,}/g) ?? []) {
				score += run.length - 2;
			}
			score += 40 * (line.match(/(?=10111010000|00001011101)/g) ?? []).length;
		}
		let dark = 0;
		for (let y = 0; y < this.size; y++) {
			for (let x = 0; x < this.size; x++) {
				const here = this.dark[y]![x];
				if (here) dark++;
				if (
					y > 0 &&
					x > 0 &&
					here === this.dark[y - 1]![x] &&
					here === this.dark[y]![x - 1] &&
					here === this.dark[y - 1]![x - 1]
				) {
					score += 3;
				}
			}
		}
		const share = (dark * 20) / this.size ** 2;
		return score + 10 * Math.floor(Math.abs(share - 10));
	}
}

/** The QR code of a text, as rows of dark (true) and light modules, without the quiet margin. */
export function qrCode(text: string, mask?: number): boolean[][] {
	const bytes = new TextEncoder().encode(text);
	const version =
		BLOCKS.findIndex(([, sizes], i) => {
			const header = i + 1 < 10 ? 2 : 3; // the mode and the length, rounded up
			return bytes.length + header <= sizes.reduce((a, b) => a + b, 0);
		}) + 1;
	if (version === 0) throw new RangeError("Too long for a QR code.");
	const grid = new Grid(version);
	grid.fill(codewords(bytes, version));
	let best = mask ?? 0;
	if (mask === undefined) {
		let lowest = Infinity;
		for (let m = 0; m < MASKS.length; m++) {
			grid.mask(m);
			const penalty = grid.penalty();
			grid.mask(m);
			if (penalty < lowest) [lowest, best] = [penalty, m];
		}
	}
	grid.mask(best);
	return grid.dark;
}

/** The dark modules as one SVG path, each module one unit wide. */
export function qrPath(rows: readonly (readonly boolean[])[]): string {
	return rows
		.flatMap((row, y) =>
			row.map((dark, x) => (dark ? `M${x} ${y}h1v1h-1z` : "")),
		)
		.join("");
}
