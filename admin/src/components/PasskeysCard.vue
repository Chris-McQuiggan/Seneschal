<script setup lang="ts">
// The signed-in administrator's passkeys (ADR-027). Offered only where the browser allows them,
// which is at a host name; those there already can be removed from anywhere.
import { mdiDelete } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { PasskeyOptions, PasskeyOut, PasskeysOut } from "../api/types";
import { formatInstant } from "../format";
import { makePasskey, passkeysWork } from "../passkeys";
import { session } from "../session";

const { t } = useI18n();
const out = ref<PasskeysOut | null>(null);
/** The open dialog: adding one, or removing this one. */
const dialog = ref<"add" | PasskeyOut | null>(null);
const name = ref("");
const password = ref("");
const loadError = ref("");
const error = ref("");
const busy = ref(false);

const offered = computed(() => out.value?.host != null && passkeysWork());
const title = computed(() =>
	dialog.value === "add" || !dialog.value
		? t("passkeys.add")
		: t("passkeys.removeNamed", { name: dialog.value.name }),
);

function message(err: unknown): string {
	if (err instanceof DOMException) {
		return err.name === "InvalidStateError"
			? t("passkeys.already")
			: t("passkeys.notMade");
	}
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	try {
		out.value = await api<PasskeysOut>("GET", "/account/passkeys");
	} catch (err) {
		loadError.value = message(err);
	}
}

function open(what: "add" | PasskeyOut): void {
	name.value = "";
	password.value = "";
	error.value = "";
	dialog.value = what;
}

async function submit(): Promise<void> {
	busy.value = true;
	error.value = "";
	try {
		if (dialog.value === "add") {
			const { options } = await api<PasskeyOptions>(
				"POST",
				"/account/passkeys/begin",
				{ password: password.value },
			);
			await api<void>("POST", "/account/passkeys", {
				name: name.value,
				credential: await makePasskey(options),
			});
		} else if (dialog.value) {
			await api<void>("POST", `/account/passkeys/${dialog.value.id}/remove`, {
				password: password.value,
			});
		}
		dialog.value = null;
		password.value = "";
		await load();
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}

onMounted(load);
</script>

<template>
	<v-alert v-if="loadError" type="error" class="mt-6" :text="loadError" />
	<v-card
		v-if="out && (offered || out.passkeys.length)"
		class="mt-6"
		:title="t('passkeys.title')"
		data-test="passkeys"
	>
		<v-card-text>
			<p>{{ t("passkeys.intro") }}</p>
			<p v-if="offered" class="mt-2">
				{{ t("passkeys.host", { host: out.host }) }}
			</p>
		</v-card-text>
		<v-table v-if="out.passkeys.length">
			<thead>
				<tr>
					<th>{{ t("common.name") }}</th>
					<th>{{ t("passkeys.worksOn") }}</th>
					<th>{{ t("passkeys.added") }}</th>
					<th>{{ t("passkeys.lastUsed") }}</th>
					<th />
				</tr>
			</thead>
			<tbody>
				<tr v-for="passkey in out.passkeys" :key="passkey.id">
					<td>{{ passkey.name }}</td>
					<td>{{ passkey.host }}</td>
					<td>{{ formatInstant(passkey.created_ms) }}</td>
					<td>
						{{
							passkey.last_used_ms === null
								? t("passkeys.never")
								: formatInstant(passkey.last_used_ms)
						}}
					</td>
					<td class="text-right">
						<v-btn
							:icon="mdiDelete"
							:aria-label="t('passkeys.removeNamed', { name: passkey.name })"
							variant="text"
							size="small"
							@click="open(passkey)"
						/>
					</td>
				</tr>
			</tbody>
		</v-table>
		<v-card-actions v-if="offered">
			<v-btn color="primary" data-test="passkey-add" @click="open('add')">
				{{ t("passkeys.add") }}
			</v-btn>
		</v-card-actions>
	</v-card>

	<v-dialog :model-value="dialog !== null" max-width="480" persistent>
		<v-card :title="title">
			<v-form @submit.prevent="submit">
				<v-card-text>
					<p class="mb-4">
						{{
							dialog === "add"
								? t("passkeys.addIntro")
								: t("passkeys.removeIntro")
						}}
					</p>
					<v-text-field
						:model-value="session.account?.name ?? ''"
						:label="t('common.name')"
						name="username"
						autocomplete="username"
						readonly
					/>
					<v-text-field
						v-model="password"
						:label="t('twoStep.yourPassword')"
						type="password"
						name="current-password"
						autocomplete="current-password"
						required
					/>
					<!-- After the password, or password managers take it for the account's name. -->
					<v-text-field
						v-if="dialog === 'add'"
						v-model="name"
						:label="t('passkeys.name')"
						:hint="t('passkeys.nameHint')"
						name="passkey-label"
						autocomplete="off"
						maxlength="64"
						class="mt-2"
						persistent-hint
						required
					/>
					<v-alert v-if="error" type="error" class="mt-4" :text="error" />
				</v-card-text>
				<v-card-actions>
					<v-spacer />
					<v-btn variant="text" @click="dialog = null">
						{{ t("common.cancel") }}
					</v-btn>
					<v-btn
						type="submit"
						color="primary"
						:disabled="!password || (dialog === 'add' && !name.trim())"
						:loading="busy"
					>
						{{ dialog === "add" ? t("common.add") : t("common.delete") }}
					</v-btn>
				</v-card-actions>
			</v-form>
		</v-card>
	</v-dialog>
</template>
