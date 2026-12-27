// The QR code encoder, against codes made by python-qrcode with the same mask.
import { createHash } from "node:crypto";
import { describe, expect, it } from "vitest";
import { qrCode, qrPath } from "../src/qr";

/** The text, the mask, the version it needs and the SHA-256 of its modules, as rows of 0 and 1. */
const EXPECTED: [string, number, number, string][] = [
	[
		"Hi",
		0,
		1,
		"da359caea8895b421a7e65f47c146074c70504abffade1febd423013e8affb40",
	],
	[
		"Hi",
		5,
		1,
		"aa45df95288ed3c4f84cc0664f7e01ba01b72b7db01126b0b913d06bdd821353",
	],
	[
		"otpauth://totp/Seneschal:Robin?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=Seneschal",
		0,
		6,
		"eeaf8b27f11800b55e7116bccd4ceace54dcb83809247aa021a26e6d5d39a2e1",
	],
	[
		"otpauth://totp/Seneschal:Robin?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=Seneschal",
		5,
		6,
		"84ea700b590588541598c72a9fe883f28d61f1ed891403585264b8f660ed8753",
	],
	[
		"otpauth://totp/Seneschal:Robin?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=Seneschal&x=éééééééééééééééééééé",
		0,
		8,
		"b2cb0613444e4b2169d7aa46e6563591ddc03c29e7057b777218e339e374de50",
	],
	[
		"otpauth://totp/Seneschal:Robin?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=Seneschal&x=éééééééééééééééééééé",
		5,
		8,
		"f24888480ec6fc4f7cf09b6b7a887132848f20b364f9538ffd721a3721054a43",
	],
	[
		"otpauth://totp/Seneschal:Robin?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=Seneschal&x=zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",
		0,
		9,
		"6a74df755ab12bfbe74073beafd3459a956b6da90deb72c987c49ba3ef7b3f03",
	],
	[
		"otpauth://totp/Seneschal:Robin?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=Seneschal&x=zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",
		5,
		9,
		"a409ebda64da2e8d98fa08c5c110b72d8bfb6d7ed8e4c49cc755e208178f9eb7",
	],
];

function hash(rows: boolean[][]): string {
	const text = rows
		.map((row) => row.map((dark) => (dark ? "1" : "0")).join(""))
		.join("\n");
	return createHash("sha256").update(text).digest("hex");
}

describe("QR codes", () => {
	it.each(EXPECTED)("draws %s with mask %i", (text, mask, version, sha) => {
		const rows = qrCode(text, mask);
		expect(rows).toHaveLength(17 + 4 * version);
		expect(hash(rows)).toBe(sha);
	});

	it("chooses one of the eight masks itself", () => {
		const text = EXPECTED[2]![0];
		const all = Array.from({ length: 8 }, (_, mask) =>
			hash(qrCode(text, mask)),
		);
		expect(all).toContain(hash(qrCode(text)));
	});

	it("holds 213 bytes and refuses more", () => {
		expect(qrCode("x".repeat(213))).toHaveLength(57);
		expect(() => qrCode("x".repeat(214))).toThrow(RangeError);
	});

	it("draws dark modules as a path", () => {
		expect(
			qrPath([
				[true, false],
				[false, true],
			]),
		).toBe("M0 0h1v1h-1zM1 1h1v1h-1z");
	});
});
