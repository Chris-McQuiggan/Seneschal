<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import BackupCard from "../components/BackupCard.vue";
import CompanionsCard from "../components/CompanionsCard.vue";
import MonitoringCard from "../components/MonitoringCard.vue";
import RetentionCard from "../components/RetentionCard.vue";
import SettingsTransferCard from "../components/SettingsTransferCard.vue";
import UpdatesCard from "../components/UpdatesCard.vue";
import type {
	CoreSettings,
	CoreSettingsIn,
	CoreSettingsOut,
	TlsOut,
} from "../api/types";

const { t } = useI18n();
const loaded = ref<CoreSettingsOut | null>(null);
const form = ref<Required<CoreSettings>>({
	ha_url: "",
	allowed_hosts: [],
	announce: true,
	announce_addresses: [],
});
const token = ref("");
const removeToken = ref(false);
const tlsInfo = ref<TlsOut | null>(null);
const error = ref("");
const saved = ref(false);
const busy = ref(false);

function take(out: CoreSettingsOut): void {
	loaded.value = out;
	form.value = {
		ha_url: out.value.ha_url ?? "",
		allowed_hosts: [...(out.value.allowed_hosts ?? [])],
		announce: out.value.announce ?? true,
		announce_addresses: [...(out.value.announce_addresses ?? [])],
	};
	token.value = "";
	removeToken.value = false;
}

async function load(): Promise<void> {
	try {
		const [settings, tls] = await Promise.all([
			api<CoreSettingsOut>("GET", "/settings/core"),
			api<TlsOut>("GET", "/tls"),
		]);
		take(settings);
		tlsInfo.value = tls;
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

async function save(): Promise<void> {
	busy.value = true;
	error.value = "";
	saved.value = false;
	const body: CoreSettingsIn = { value: form.value };
	if (removeToken.value) body.ha_token = "";
	else if (token.value.trim()) body.ha_token = token.value.trim();
	try {
		take(await api<CoreSettingsOut>("PUT", "/settings/core", body));
		saved.value = true;
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

onMounted(load);
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("general.title") }}</h1>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<v-form v-if="loaded" @submit.prevent="save">
		<v-card class="mb-4" :title="t('general.homeAssistant')">
			<v-card-text>
				<v-text-field
					v-model="form.ha_url"
					:label="t('general.haUrl')"
					placeholder="http://homeassistant.local:8123"
					spellcheck="false"
				/>
				<v-alert
					v-if="!loaded?.secrets_unlocked"
					type="warning"
					variant="tonal"
					class="mb-4"
					:text="t('general.secretsLocked')"
				/>
				<template v-else>
					<p class="text-body-2 mb-2">
						{{
							loaded?.ha_token_set
								? t("general.tokenStored")
								: t("general.tokenMissing")
						}}
					</p>
					<v-text-field
						v-model="token"
						:label="t('general.token')"
						:hint="t('general.tokenHint')"
						:disabled="removeToken"
						type="password"
						autocomplete="off"
						persistent-hint
					/>
					<v-checkbox
						v-if="loaded?.ha_token_set"
						v-model="removeToken"
						:label="t('general.removeToken')"
						density="compact"
					/>
				</template>
			</v-card-text>
		</v-card>
		<v-card class="mb-4" :title="t('general.endpoints')">
			<v-card-text>
				<v-combobox
					v-model="form.allowed_hosts"
					:label="t('general.allowedHosts')"
					:hint="t('general.allowedHostsHint')"
					persistent-hint
					multiple
					chips
					closable-chips
					class="mb-4"
				/>
				<v-switch
					v-model="form.announce"
					:label="t('general.announce')"
					color="primary"
					inset
				/>
				<v-combobox
					v-model="form.announce_addresses"
					:disabled="!form.announce"
					:label="t('general.announceAddresses')"
					:hint="t('general.announceAddressesHint')"
					persistent-hint
					multiple
					chips
					closable-chips
				/>
			</v-card-text>
		</v-card>
		<div class="d-flex align-center ga-4 mb-6">
			<v-btn type="submit" color="primary" :loading="busy">{{
				t("common.save")
			}}</v-btn>
			<span v-if="saved" class="text-success">{{ t("common.saved") }}</span>
		</div>
	</v-form>
	<v-progress-linear v-else-if="!error" indeterminate />
	<CompanionsCard />
	<RetentionCard />
	<SettingsTransferCard @applied="load" />
	<BackupCard />
	<MonitoringCard />
	<UpdatesCard />
	<v-card v-if="tlsInfo?.fingerprint" :title="t('general.certificate')">
		<v-card-text>
			<p class="text-body-2 mb-2">
				{{
					tlsInfo.self_signed
						? t("general.selfSigned")
						: t("general.configured")
				}}
			</p>
			<p class="text-caption">{{ t("general.fingerprint") }}</p>
			<code class="text-body-2" style="word-break: break-all">{{
				tlsInfo.fingerprint
			}}</code>
		</v-card-text>
	</v-card>
</template>
