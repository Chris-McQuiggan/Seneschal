<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { api, ApiError } from "../api/client";
import type { SetupState } from "../api/types";
import { passkeysWork } from "../passkeys";
import { safeNext } from "../router";
import { signIn, signInWithPasskey } from "../session";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const name = ref("");
const password = ref("");
const code = ref("");
/** The password was right and the account also needs a code (ADR-027). */
const codeNeeded = ref(false);
/** There is a passkey for the host name this page was opened by. */
const passkeys = ref(false);
const error = ref("");
const busy = ref(false);

async function submit(): Promise<void> {
	busy.value = true;
	error.value = "";
	try {
		await signIn({
			name: name.value,
			password: password.value,
			...(codeNeeded.value ? { code: code.value } : {}),
		});
		password.value = "";
		await router.push(safeNext(route.query.next));
	} catch (err) {
		if (err instanceof ApiError && err.code === "code_needed") {
			if (!codeNeeded.value) {
				codeNeeded.value = true;
				return;
			}
		}
		code.value = "";
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

async function withPasskey(): Promise<void> {
	busy.value = true;
	error.value = "";
	try {
		await signInWithPasskey();
		await router.push(safeNext(route.query.next));
	} catch (err) {
		if (err instanceof DOMException) error.value = t("signIn.passkeyNotUsed");
		else error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

onMounted(async () => {
	if (!passkeysWork()) return;
	try {
		passkeys.value = (await api<SetupState>("GET", "/setup")).passkeys;
	} catch {
		// The password still works, and says what is wrong if the core does not answer.
	}
});

function startAgain(): void {
	codeNeeded.value = false;
	password.value = "";
	code.value = "";
	error.value = "";
}
</script>

<template>
	<v-card max-width="420" class="mx-auto" :title="t('signIn.title')">
		<v-card-text>
			<v-alert
				v-if="route.query.changed"
				type="info"
				variant="tonal"
				class="mb-4"
				:text="t('accounts.changed')"
			/>
			<!-- Hidden rather than removed, so a password manager still sees what it saves. -->
			<v-form v-show="!codeNeeded" @submit.prevent="submit">
				<v-text-field
					v-model="name"
					:label="t('common.name')"
					name="username"
					autocomplete="username"
					required
				/>
				<v-text-field
					v-model="password"
					:label="t('common.password')"
					type="password"
					name="password"
					autocomplete="current-password"
					required
				/>
				<v-alert
					v-if="error && !codeNeeded"
					type="error"
					class="my-4"
					:text="error"
				/>
				<v-btn type="submit" color="primary" :loading="busy" block>
					{{ t("signIn.submit") }}
				</v-btn>
				<v-btn
					v-if="passkeys"
					variant="outlined"
					class="mt-4"
					data-test="passkey"
					:disabled="busy"
					block
					@click="withPasskey"
				>
					{{ t("signIn.passkey") }}
				</v-btn>
			</v-form>
			<!-- A form of its own: beside a name and password, password managers take the code's
			     field for a name and do not offer the code. -->
			<v-form v-if="codeNeeded" @submit.prevent="submit">
				<p class="mb-4">{{ t("signIn.codeIntro") }}</p>
				<v-text-field
					v-model="code"
					:label="t('signIn.code')"
					:hint="t('signIn.codeHint')"
					name="one-time-code"
					autocomplete="one-time-code"
					autocapitalize="characters"
					class="mb-4"
					persistent-hint
					autofocus
					required
				/>
				<v-alert v-if="error" type="error" class="my-4" :text="error" />
				<v-btn type="submit" color="primary" :loading="busy" block>
					{{ t("signIn.submit") }}
				</v-btn>
				<v-btn variant="text" class="mt-2" block @click="startAgain">
					{{ t("signIn.startAgain") }}
				</v-btn>
			</v-form>
		</v-card-text>
	</v-card>
</template>
