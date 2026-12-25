// Passkeys (ADR-027): between WebAuthn's JSON, which the core speaks, and the browser's own
// objects. Converted here rather than with the browser's toJSON(), which the credentials that
// password managers hand over do not all have.

/** Whether this browser can use passkeys on this page. */
export function passkeysWork(): boolean {
	return window.isSecureContext && "PublicKeyCredential" in window;
}

export function fromBase64Url(text: string): Uint8Array<ArrayBuffer> {
	const binary = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
	return Uint8Array.from(binary, (c) => c.charCodeAt(0));
}

export function toBase64Url(data: ArrayBuffer): string {
	const binary = Array.from(new Uint8Array(data), (b) =>
		String.fromCharCode(b),
	).join("");
	return btoa(binary)
		.replace(/\+/g, "-")
		.replace(/\//g, "_")
		.replace(/=+$/, "");
}

type Json = Record<string, unknown>;

function descriptors(list: unknown): PublicKeyCredentialDescriptor[] {
	return ((list ?? []) as { id: string }[]).map(({ id }) => ({
		type: "public-key",
		id: fromBase64Url(id),
	}));
}

/** Has the browser make a passkey; returns WebAuthn's RegistrationResponseJSON. */
export async function makePasskey(options: Json): Promise<Json> {
	const user = options.user as {
		id: string;
		name: string;
		displayName: string;
	};
	const made = (await navigator.credentials.create({
		publicKey: {
			...(options as unknown as PublicKeyCredentialCreationOptions),
			challenge: fromBase64Url(options.challenge as string),
			user: { ...user, id: fromBase64Url(user.id) },
			excludeCredentials: descriptors(options.excludeCredentials),
		},
	})) as PublicKeyCredential;
	const response = made.response as AuthenticatorAttestationResponse;
	return {
		id: toBase64Url(made.rawId),
		rawId: toBase64Url(made.rawId),
		type: "public-key",
		response: {
			clientDataJSON: toBase64Url(response.clientDataJSON),
			attestationObject: toBase64Url(response.attestationObject),
		},
	};
}

/** Has the browser sign in with a passkey; returns WebAuthn's AuthenticationResponseJSON. */
export async function usePasskey(options: Json): Promise<Json> {
	const used = (await navigator.credentials.get({
		publicKey: {
			...(options as unknown as PublicKeyCredentialRequestOptions),
			challenge: fromBase64Url(options.challenge as string),
			allowCredentials: descriptors(options.allowCredentials),
		},
	})) as PublicKeyCredential;
	const response = used.response as AuthenticatorAssertionResponse;
	return {
		id: toBase64Url(used.rawId),
		rawId: toBase64Url(used.rawId),
		type: "public-key",
		response: {
			clientDataJSON: toBase64Url(response.clientDataJSON),
			authenticatorData: toBase64Url(response.authenticatorData),
			signature: toBase64Url(response.signature),
		},
	};
}
