// The signed-in administrator, if any, and whether the install still needs its first account.
import { reactive, readonly } from "vue";
import { api, ApiError, setCsrf, whenSignedOut } from "./api/client";
import { forgetCapture } from "./capture";
import { usePasskey } from "./passkeys";
import type {
	AccountOut,
	PasskeyOptions,
	SessionOut,
	SetupRequest,
	SetupState,
	SignIn,
} from "./api/types";

interface State {
	loaded: boolean;
	needsAccount: boolean;
	account: AccountOut | null;
}

const state = reactive<State>({
	loaded: false,
	needsAccount: false,
	account: null,
});

export const session = readonly(state);

function signedIn(out: SessionOut): void {
	state.account = out.account;
	state.needsAccount = false;
	setCsrf(out.csrf);
}

export function signedOut(): void {
	state.account = null;
	setCsrf("");
	forgetCapture();
}

whenSignedOut(signedOut);

export async function loadSession(): Promise<void> {
	const setup = await api<SetupState>("GET", "/setup");
	state.needsAccount = setup.needs_account;
	if (!state.needsAccount) {
		try {
			signedIn(await api<SessionOut>("GET", "/session"));
		} catch (err) {
			if (!(err instanceof ApiError && err.status === 401)) throw err;
			signedOut();
		}
	}
	state.loaded = true;
}

export async function createFirstAccount(request: SetupRequest): Promise<void> {
	signedIn(await api<SessionOut>("POST", "/setup", request));
}

export async function signIn(request: SignIn): Promise<void> {
	signedIn(await api<SessionOut>("POST", "/session", request));
}

export async function signInWithPasskey(): Promise<void> {
	const { options } = await api<PasskeyOptions>(
		"POST",
		"/session/passkey/begin",
	);
	signedIn(
		await api<SessionOut>("POST", "/session/passkey", {
			credential: await usePasskey(options),
		}),
	);
}

export async function signOut(): Promise<void> {
	try {
		await api<void>("DELETE", "/session");
	} finally {
		signedOut();
	}
}

/** For tests: forget everything. */
export function resetSession(): void {
	state.loaded = false;
	state.needsAccount = false;
	signedOut();
}
