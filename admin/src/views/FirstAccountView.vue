<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { createFirstAccount } from "../session";

const { t } = useI18n();
const router = useRouter();
const code = ref("");
const name = ref("");
const password = ref("");
const error = ref("");
const busy = ref(false);

async function submit(): Promise<void> {
	busy.value = true;
	error.value = "";
	try {
		await createFirstAccount({
			code: code.value,
			name: name.value,
			password: password.value,
		});
		await router.push({ name: "overview" });
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}
</script>

<template>
	<v-card max-width="520" class="mx-auto" :title="t('firstAccount.title')">
		<v-card-text>
			<p class="mb-2">{{ t("firstAccount.intro") }}</p>
			<pre
				class="mb-4 text-body-2"
			><code>{{ t("firstAccount.command") }}</code></pre>
			<v-form @submit.prevent="submit">
				<v-text-field
					v-model="code"
					:label="t('firstAccount.code')"
					name="setup-code"
					autocomplete="off"
					spellcheck="false"
					required
				/>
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
					:hint="t('firstAccount.passwordHint')"
					type="password"
					name="new-password"
					autocomplete="new-password"
					passwordrules="minlength: 12;"
					persistent-hint
					required
				/>
				<v-alert v-if="error" type="error" class="my-4" :text="error" />
				<v-btn type="submit" color="primary" class="mt-4" :loading="busy" block>
					{{ t("firstAccount.submit") }}
				</v-btn>
			</v-form>
		</v-card-text>
	</v-card>
</template>
