<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { safeNext } from "../router";
import { signIn } from "../session";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const name = ref("");
const password = ref("");
const error = ref("");
const busy = ref(false);

async function submit(): Promise<void> {
	busy.value = true;
	error.value = "";
	try {
		await signIn({ name: name.value, password: password.value });
		password.value = "";
		await router.push(safeNext(route.query.next));
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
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
				<v-alert v-if="error" type="error" class="my-4" :text="error" />
				<v-btn type="submit" color="primary" :loading="busy" block>
					{{ t("signIn.submit") }}
				</v-btn>
			</v-form>
		</v-card-text>
	</v-card>
</template>
