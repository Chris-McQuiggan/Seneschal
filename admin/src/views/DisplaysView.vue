<script setup lang="ts">
// Display clients (design 12, ADR-009): what each paired client said of itself when it last
// connected, pairing a new one, and revoking one. A new pairing's token is shown once, here.
import { mdiDelete, mdiRefresh } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	DisplayCreated,
	DisplayOut,
	DisplaysOut,
	NewDisplay,
} from "../api/types";
import { formatInstant } from "../format";

const { t } = useI18n();
const data = ref<DisplaysOut | null>(null);
const name = ref("");
const created = ref<DisplayCreated | null>(null);
const error = ref("");
const busy = ref(false);

/** What the client needs, ready to paste into its configuration. */
const settings = computed(() => {
	const c = created.value;
	if (!c) return "";
	return [
		`core_url: wss://${window.location.host}`,
		`token: ${c.token}`,
		`fingerprint: ${c.fingerprint ?? ""}`,
		`protocol: ${data.value?.protocol ?? ""}`,
	].join("\n");
});

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function state(display: DisplayOut): string {
	if (display.connected)
		return t("displays.connected", {
			since: formatInstant(display.connected_ms ?? 0),
		});
	if (display.refusal)
		return t("displays.refused", { reason: display.refusal });
	if (display.pairing.last_used_ms === null)
		return t("displays.neverConnected");
	return t("displays.notConnected", {
		when: formatInstant(display.pairing.last_used_ms),
	});
}

function where(display: DisplayOut): string {
	if (display.satellite_device_id)
		return t("displays.satellite", { device: display.satellite_device_id });
	if (display.area_id) return t("displays.area", { area: display.area_id });
	return display.connected ? t("displays.nowhere") : "";
}

async function load(): Promise<void> {
	error.value = "";
	try {
		data.value = await api<DisplaysOut>("GET", "/displays");
	} catch (err) {
		error.value = message(err);
	}
}

async function pair(): Promise<void> {
	busy.value = true;
	error.value = "";
	const body: NewDisplay = { name: name.value.trim() };
	try {
		created.value = await api<DisplayCreated>("POST", "/displays", body);
		name.value = "";
		await load();
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}

async function revoke(display: DisplayOut): Promise<void> {
	const question = t("displays.confirmRevoke", { name: display.pairing.name });
	if (!window.confirm(question)) return;
	error.value = "";
	try {
		await api<null>("DELETE", `/displays/${display.pairing.id}`);
		if (created.value?.pairing.id === display.pairing.id) created.value = null;
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

onMounted(load);
</script>

<template>
	<div class="d-flex align-center flex-wrap ga-2 mb-4">
		<h1 class="text-h5 mr-auto">{{ t("displays.title") }}</h1>
		<v-btn
			:icon="mdiRefresh"
			:aria-label="t('displays.refresh')"
			variant="text"
			@click="load"
		/>
	</div>
	<p class="text-body-2 mb-4">{{ t("displays.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="data">
		<v-table v-if="data.displays.length" class="mb-6">
			<thead>
				<tr>
					<th>{{ t("common.name") }}</th>
					<th>{{ t("displays.state") }}</th>
					<th>{{ t("displays.where") }}</th>
					<th>{{ t("displays.capabilities") }}</th>
					<th />
				</tr>
			</thead>
			<tbody>
				<tr
					v-for="display in data.displays"
					:key="display.pairing.id"
					:data-display="display.pairing.id"
				>
					<td>
						{{ display.pairing.name }}
						<div
							v-if="display.instance"
							class="text-caption text-medium-emphasis"
						>
							{{
								[display.instance, display.software].filter(Boolean).join(" · ")
							}}
						</div>
					</td>
					<td
						:class="{ 'text-warning': display.refusal && !display.connected }"
					>
						{{ state(display) }}
					</td>
					<td>{{ where(display) }}</td>
					<td>
						<v-chip
							v-for="capability in display.capabilities"
							:key="capability"
							size="x-small"
							class="mr-1"
							>{{ t(`displays.capability.${capability}`) }}</v-chip
						>
					</td>
					<td class="text-right">
						<v-btn
							:icon="mdiDelete"
							:aria-label="t('displays.revoke')"
							variant="text"
							size="small"
							@click="revoke(display)"
						/>
					</td>
				</tr>
			</tbody>
		</v-table>
		<p v-else class="text-body-2 mb-6">{{ t("displays.none") }}</p>

		<v-card :title="t('displays.pairTitle')">
			<v-card-text>
				<v-form class="d-flex align-start ga-4" @submit.prevent="pair">
					<v-text-field
						v-model="name"
						:label="t('common.name')"
						:hint="t('displays.nameHint')"
						persistent-hint
						maxlength="64"
					/>
					<v-btn
						type="submit"
						color="primary"
						class="mt-2"
						:loading="busy"
						:disabled="!name.trim()"
					>
						{{ t("displays.pair") }}
					</v-btn>
				</v-form>
				<div v-if="created" class="mt-4" data-test="new-display">
					<v-alert
						type="info"
						variant="tonal"
						class="mb-2"
						:text="t('displays.showOnce', { name: created.pairing.name })"
					/>
					<pre
						class="text-body-2 pa-2"
						style="white-space: pre-wrap; word-break: break-all"
						>{{ settings }}</pre>
				</div>
			</v-card-text>
		</v-card>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
</template>
