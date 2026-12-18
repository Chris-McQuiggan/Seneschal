<script setup lang="ts">
// Monitoring tokens (ADR-022): for Home Assistant's RESTful sensor or Prometheus to read the
// health summary. A new token is shown once, here, and never again.
import { mdiDelete } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	MonitoringToken,
	MonitoringIn,
	MonitoringOut,
	MonitoringTokenCreated,
	NewMonitoringToken,
} from "../api/types";
import { formatInstant } from "../format";
import { restartCore } from "../restart";

const { t } = useI18n();
const tokens = ref<MonitoringToken[] | null>(null);
const name = ref("");
const created = ref<MonitoringTokenCreated | null>(null);
const error = ref("");
const busy = ref(false);
const settings = ref<MonitoringOut | null>(null);
const metricsUrl = computed(() => `https://${window.location.host}/metrics`);

const url = computed(() => `https://${window.location.host}/api/health`);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	try {
		[tokens.value, settings.value] = await Promise.all([
			api<MonitoringToken[]>("GET", "/monitoring-tokens"),
			api<MonitoringOut>("GET", "/settings/monitoring"),
		]);
		otlp.value = settings.value?.value.otlp_endpoint ?? "";
	} catch (err) {
		error.value = message(err);
	}
}

async function issue(): Promise<void> {
	busy.value = true;
	error.value = "";
	const body: NewMonitoringToken = { name: name.value.trim() };
	try {
		created.value = await api<MonitoringTokenCreated>(
			"POST",
			"/monitoring-tokens",
			body,
		);
		name.value = "";
		await load();
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}

async function revoke(token: MonitoringToken): Promise<void> {
	if (!window.confirm(t("monitoring.confirmRevoke", { name: token.name })))
		return;
	error.value = "";
	try {
		await api<null>("DELETE", `/monitoring-tokens/${token.id}`);
		if (created.value?.monitoring_token.id === token.id) created.value = null;
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

const otlp = ref("");
const headers = ref("");
const otlpSaved = ref(false);
const restarting = ref(false);

async function save(body: MonitoringIn): Promise<boolean> {
	error.value = "";
	try {
		settings.value = await api<MonitoringOut>(
			"PUT",
			"/settings/monitoring",
			body,
		);
		otlp.value = settings.value.value.otlp_endpoint ?? "";
		return true;
	} catch (err) {
		error.value = message(err);
		return false;
	}
}

/** OTLP export starts with the core, so a change to it offers a restart, once. */
async function changedOtlp(): Promise<void> {
	otlpSaved.value = true;
	if (window.confirm(t("restart.afterChange"))) await restart();
}

async function saveOtlp(): Promise<void> {
	if (!settings.value) return;
	otlpSaved.value = false;
	const endpoint = otlp.value.trim();
	const body: MonitoringIn = {
		value: { ...settings.value.value, otlp_endpoint: endpoint },
	};
	if (headers.value.trim()) body.otlp_headers = headers.value;
	const changed =
		endpoint !== (settings.value.value.otlp_endpoint ?? "") ||
		body.otlp_headers !== undefined;
	if (await save(body)) {
		headers.value = "";
		if (changed) await changedOtlp();
	}
}

async function removeHeaders(): Promise<void> {
	if (!settings.value) return;
	otlpSaved.value = false;
	const changed = settings.value.otlp_headers_set;
	if (
		(await save({ value: settings.value.value, otlp_headers: "" })) &&
		changed
	)
		await changedOtlp();
}

async function setPrometheus(on: boolean | null): Promise<void> {
	if (!settings.value) return;
	await save({ value: { ...settings.value.value, prometheus: on === true } });
}

async function restart(): Promise<void> {
	restarting.value = true;
	error.value = "";
	try {
		if (!(await restartCore())) error.value = t("restart.slow");
	} catch (err) {
		error.value = message(err);
	} finally {
		restarting.value = false;
	}
}

onMounted(load);
</script>

<template>
	<v-card class="mb-4" :title="t('monitoring.title')">
		<v-card-text>
			<p class="text-body-2 mb-4">{{ t("monitoring.about", { url }) }}</p>
			<v-alert v-if="error" type="error" class="mb-4" :text="error" />
			<template v-if="tokens">
				<v-switch
					v-if="settings"
					:model-value="settings.value.prometheus ?? false"
					:label="t('monitoring.prometheus')"
					:hint="t('monitoring.prometheusHint', { url: metricsUrl })"
					persistent-hint
					color="primary"
					inset
					class="mb-4"
					data-test="prometheus"
					@update:model-value="setPrometheus"
				/>
				<v-form
					v-if="settings"
					class="d-flex align-start ga-4 mb-4"
					@submit.prevent="saveOtlp().catch(() => {})"
				>
					<v-text-field
						v-model="otlp"
						:label="t('monitoring.otlp')"
						:hint="t('monitoring.otlpHint')"
						persistent-hint
						placeholder="http://collector.example:4318"
						spellcheck="false"
						data-test="otlp"
					/>
					<v-btn type="submit" class="mt-2" data-test="save-otlp">{{
						t("common.save")
					}}</v-btn>
				</v-form>
				<v-textarea
					v-if="settings?.secrets_unlocked"
					v-model="headers"
					:label="t('monitoring.headers')"
					:hint="
						settings.otlp_headers_set
							? t('monitoring.headersStored')
							: t('monitoring.headersHint')
					"
					persistent-hint
					rows="2"
					auto-grow
					spellcheck="false"
					autocomplete="off"
					class="mb-2"
					data-test="otlp-headers"
				/>
				<v-btn
					v-if="settings?.otlp_headers_set"
					variant="text"
					size="small"
					class="mb-4"
					data-test="remove-headers"
					@click="removeHeaders"
					>{{ t("monitoring.removeHeaders") }}</v-btn
				>
				<div
					v-if="otlpSaved"
					class="d-flex align-center ga-4 mb-4"
					data-test="otlp-saved"
				>
					<span class="text-success">{{ t("monitoring.otlpSaved") }}</span>
					<v-btn
						variant="outlined"
						size="small"
						:loading="restarting"
						data-test="restart"
						@click="restart"
						>{{ t("restart.seneschal") }}</v-btn
					>
				</div>
				<v-table
					v-if="tokens?.length"
					density="compact"
					class="mb-4"
					data-test="monitoring-tokens"
				>
					<thead>
						<tr>
							<th>{{ t("monitoring.name") }}</th>
							<th>{{ t("companions.created") }}</th>
							<th>{{ t("companions.lastUsed") }}</th>
							<th />
						</tr>
					</thead>
					<tbody>
						<tr v-for="token in tokens ?? []" :key="token.id">
							<td>{{ token.name }}</td>
							<td>{{ formatInstant(token.created_ms) }}</td>
							<td>
								{{
									token.last_used_ms === null
										? t("companions.never")
										: formatInstant(token.last_used_ms)
								}}
							</td>
							<td class="text-right">
								<v-btn
									:icon="mdiDelete"
									:aria-label="t('companions.revoke')"
									variant="text"
									size="small"
									:data-revoke="token.id"
									@click="revoke(token)"
								/>
							</td>
						</tr>
					</tbody>
				</v-table>
				<v-form
					class="d-flex align-start ga-4"
					data-test="token-form"
					@submit.prevent="issue"
				>
					<v-text-field
						v-model="name"
						:label="t('monitoring.name')"
						:hint="t('monitoring.nameHint')"
						persistent-hint
						maxlength="64"
						data-test="monitoring-name"
					/>
					<v-btn
						type="submit"
						color="primary"
						class="mt-2"
						:loading="busy"
						:disabled="!name.trim()"
						data-test="issue-token"
					>
						{{ t("monitoring.issue") }}
					</v-btn>
				</v-form>
				<div v-if="created" class="mt-4" data-test="new-token">
					<v-alert
						type="info"
						variant="tonal"
						class="mb-2"
						:text="
							t('monitoring.showOnce', { name: created.monitoring_token.name })
						"
					/>
					<pre
						class="text-body-2 pa-2"
						style="white-space: pre-wrap; word-break: break-all"
						>{{ `Authorization: Bearer ${created.token}` }}</pre>
				</div>
			</template>
			<v-progress-linear v-else-if="!error" indeterminate />
		</v-card-text>
	</v-card>
</template>
