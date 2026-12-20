// The Admin API client (ADR-023 5): JSON over the core's own origin, with the session's CSRF
// token on every request that changes something.
import type { ErrorOut, SettingsProblem } from "./types";

export type Method = "GET" | "POST" | "PUT" | "DELETE";

export class ApiError extends Error {
	constructor(
		readonly status: number,
		readonly code: string,
		message: string,
		/** Each problem with settings that do not validate, by field. */
		readonly problems: SettingsProblem[] = [],
	) {
		super(message);
		this.name = "ApiError";
	}
}

let csrf = "";
let onSignedOut: (() => void) | null = null;

export function setCsrf(token: string): void {
	csrf = token;
}

/** Called when the core says the session has ended, so the panel can ask to sign in again. */
export function whenSignedOut(handler: () => void): void {
	onSignedOut = handler;
}

function isErrorOut(data: unknown): data is ErrorOut {
	return typeof data === "object" && data !== null && "error" in data;
}

async function send(
	method: Method,
	path: string,
	body: unknown,
	accept: string,
): Promise<Response> {
	const headers: Record<string, string> = { Accept: accept };
	const file = body instanceof Blob;
	const form = body instanceof FormData;
	// A form sets its own Content-Type, with the boundary between its parts.
	if (body !== undefined && !form) {
		headers["Content-Type"] = file
			? body.type || "application/octet-stream"
			: "application/json";
	}
	if (method !== "GET" && csrf) headers["X-CSRF-Token"] = csrf;
	const response = await fetch(`/api/admin${path}`, {
		method,
		headers,
		credentials: "same-origin",
		body:
			body === undefined
				? null
				: file || form
					? (body as BodyInit)
					: JSON.stringify(body),
	});
	if (!response.ok) {
		const data: unknown = await response.json().catch(() => null);
		const error = isErrorOut(data) ? data.error : undefined;
		const code = error?.code ?? `http_${response.status}`;
		if (response.status === 401 && code === "signed_out") onSignedOut?.();
		throw new ApiError(
			response.status,
			code,
			error?.message ?? (response.statusText || `HTTP ${response.status}`),
			error?.problems ?? [],
		);
	}
	return response;
}

/** Sends a file as it is, such as a character archive, and reads a JSON reply. */
export async function apiUpload<T>(
	method: Method,
	path: string,
	file: Blob,
): Promise<T> {
	return api<T>(method, path, file);
}

/** Sends a multipart form, such as a backup with its passphrase, and reads a JSON reply. */
export async function apiForm<T>(
	method: Method,
	path: string,
	form: FormData,
): Promise<T> {
	return api<T>(method, path, form);
}

export async function api<T>(
	method: Method,
	path: string,
	body?: unknown,
): Promise<T> {
	const response = await send(method, path, body, "application/json");
	if (response.status === 204) return undefined as T;
	return (await response.json().catch(() => null)) as T;
}

/** A reply that is not JSON, such as a voice preview's audio. */
export async function apiBlob(
	method: Method,
	path: string,
	body?: unknown,
): Promise<Blob> {
	return (await send(method, path, body, "*/*")).blob();
}
