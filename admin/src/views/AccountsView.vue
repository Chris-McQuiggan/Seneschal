<script setup lang="ts">
import { mdiDelete } from "@mdi/js";
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { api } from "../api/client";
import type { AccountOut, NewAccount, PasswordChange } from "../api/types";
import { formatInstant } from "../format";
import { session, signedOut } from "../session";

const { t } = useI18n();
const router = useRouter();
const route = useRoute();
const accounts = ref<AccountOut[]>([]);
const error = ref("");
const adding = ref(false);
const newAccount = ref<NewAccount>({ name: "", password: "" });
const changing = ref(false);
const change = ref<PasswordChange>({ current: "", new: "" });
const dialogError = ref("");

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	try {
		accounts.value = await api<AccountOut[]>("GET", "/accounts");
	} catch (err) {
		error.value = message(err);
	}
}

async function add(): Promise<void> {
	dialogError.value = "";
	try {
		await api<AccountOut>("POST", "/accounts", newAccount.value);
		adding.value = false;
		newAccount.value = { name: "", password: "" };
		await load();
	} catch (err) {
		dialogError.value = message(err);
	}
}

async function remove(account: AccountOut): Promise<void> {
	if (!window.confirm(t("accounts.confirmDelete", { name: account.name })))
		return;
	try {
		await api<void>("DELETE", `/accounts/${account.id}`);
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

async function changePassword(): Promise<void> {
	dialogError.value = "";
	try {
		await api<void>("POST", "/account/password", change.value);
		changing.value = false;
		signedOut();
		await router.push({ name: "sign-in", query: { changed: "1" } });
	} catch (err) {
		dialogError.value = message(err);
	}
}

onMounted(async () => {
	// Password managers reach the password change through /.well-known/change-password.
	if (route.query["change-password"] !== undefined) {
		changing.value = true;
		await router.replace({ query: {} });
	}
	await load();
});
</script>

<template>
	<div class="d-flex align-center flex-wrap ga-2 mb-4">
		<h1 class="text-h5 mr-auto">{{ t("accounts.title") }}</h1>
		<v-btn color="primary" @click="((adding = true), (dialogError = ''))">{{
			t("accounts.add")
		}}</v-btn>
		<v-btn variant="outlined" @click="((changing = true), (dialogError = ''))">
			{{ t("accounts.changePassword") }}
		</v-btn>
	</div>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<v-table>
		<thead>
			<tr>
				<th>{{ t("common.name") }}</th>
				<th>{{ t("accounts.created") }}</th>
				<th />
			</tr>
		</thead>
		<tbody>
			<tr v-for="account in accounts" :key="account.id">
				<td>
					{{ account.name }}
					<v-chip
						v-if="account.id === session.account?.id"
						size="x-small"
						class="ml-2"
					>
						{{ t("accounts.you") }}
					</v-chip>
				</td>
				<td>{{ formatInstant(account.created_ms) }}</td>
				<td class="text-right">
					<v-btn
						v-if="account.id !== session.account?.id"
						:icon="mdiDelete"
						:aria-label="t('common.delete')"
						variant="text"
						size="small"
						@click="remove(account)"
					/>
				</td>
			</tr>
		</tbody>
	</v-table>

	<v-dialog v-model="adding" max-width="480">
		<v-card :title="t('accounts.add')">
			<v-form @submit.prevent="add">
				<v-card-text>
					<v-text-field
						v-model="newAccount.name"
						:label="t('common.name')"
						name="new-account-name"
						autocomplete="off"
					/>
					<v-text-field
						v-model="newAccount.password"
						:label="t('common.password')"
						:hint="t('firstAccount.passwordHint')"
						type="password"
						name="new-account-password"
						autocomplete="new-password"
						passwordrules="minlength: 12;"
						persistent-hint
					/>
					<v-alert
						v-if="dialogError"
						type="error"
						class="mt-4"
						:text="dialogError"
					/>
				</v-card-text>
				<v-card-actions>
					<v-spacer />
					<v-btn variant="text" @click="adding = false">{{
						t("common.cancel")
					}}</v-btn>
					<v-btn type="submit" color="primary">{{ t("common.add") }}</v-btn>
				</v-card-actions>
			</v-form>
		</v-card>
	</v-dialog>

	<v-dialog v-model="changing" max-width="480">
		<v-card :title="t('accounts.changePassword')">
			<v-form @submit.prevent="changePassword">
				<v-card-text>
					<v-text-field
						:model-value="session.account?.name ?? ''"
						:label="t('common.name')"
						name="username"
						autocomplete="username"
						readonly
						data-test="change-username"
					/>
					<v-text-field
						v-model="change.current"
						:label="t('accounts.current')"
						type="password"
						name="current-password"
						autocomplete="current-password"
					/>
					<v-text-field
						v-model="change.new"
						:label="t('accounts.new')"
						:hint="t('firstAccount.passwordHint')"
						type="password"
						name="new-password"
						autocomplete="new-password"
						passwordrules="minlength: 12;"
						persistent-hint
					/>
					<v-alert
						v-if="dialogError"
						type="error"
						class="mt-4"
						:text="dialogError"
					/>
				</v-card-text>
				<v-card-actions>
					<v-spacer />
					<v-btn variant="text" @click="changing = false">{{
						t("common.cancel")
					}}</v-btn>
					<v-btn type="submit" color="primary">{{ t("common.save") }}</v-btn>
				</v-card-actions>
			</v-form>
		</v-card>
	</v-dialog>
</template>
