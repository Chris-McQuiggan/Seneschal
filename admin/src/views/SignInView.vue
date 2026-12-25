<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { ApiError } from "../api/client";
import { safeNext } from "../router";
import { signIn } from "../session";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const name = ref("");
const password = ref("");
const code = ref("");
/** The password was right and the account also needs a code (ADR-027). */
const codeNeeded = ref(false);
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
			<v-form @submit.prevent="submit">
				<p v-if="codeNeeded" class="mb-4">{{ t("signIn.codeIntro") }}</p>
				<!-- Hidden rather than removed, so a password manager still sees what it saves. -->
				<v-text-field
					v-show="!codeNeeded"
					v-model="name"
					:label="t('common.name')"
					name="username"
					autocomplete="username"
					required
				/>
				<v-text-field
					v-show="!codeNeeded"
					v-model="password"
					:label="t('common.password')"
					type="password"
					name="password"
					autocomplete="current-password"
					required
				/>
				<v-text-field
					v-if="codeNeeded"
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
				<v-btn
					v-if="codeNeeded"
					variant="text"
					class="mt-2"
					block
					@click="startAgain"
				>
					{{ t("signIn.startAgain") }}
				</v-btn>
			</v-form>
		</v-card-text>
	</v-card>
</template>
