<script setup lang="ts">
// The speaker ID service (design 4.3): whether it is connected, its pairings, and pairing one
// on another host. A new pairing's token is shown once, here, and never again.
import { mdiDelete } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	CompanionsOut,
	NewPairing,
	Pairing,
	PairingCreated,
} from "../api/types";
import { formatInstant } from "../format";

const { t } = useI18n();
const data = ref<CompanionsOut | null>(null);
const name = ref("");
const created = ref<PairingCreated | null>(null);
const error = ref("");
const busy = ref(false);

const companion = computed(
	() => data.value?.companions.find((c) => c.kind === "speaker_id") ?? null,
);

const pairings = computed(
	() => data.value?.pairings.filter((p) => p.kind === "speaker_id") ?? [],
);

const status = computed(
	(): { type: "success" | "warning" | "info"; text: string } => {
		const c = companion.value;
		if (c?.connected && c.state === "ok")
			return {
				type: "success",
				text: t("companions.connected", { version: c.version }),
			};
		if (c?.connected)
			return {
				type: "warning",
				text: t("companions.connectedNotReady", {
					reason: c.reason || c.state,
				}),
			};
		if (c?.refusal)
			return {
				type: "warning",
				text: t("companions.refused", { reason: c.refusal }),
			};
		if (c?.paired)
			return { type: "warning", text: t("companions.notConnected") };
		return { type: "info", text: t("companions.notSetUp") };
	},
);

/** The settings the service on another host needs, ready to paste into its environment. */
const settings = computed(() => {
	const c = created.value;
	if (!c) return "";
	return [
		`SENESCHAL_CORE_URL=wss://${window.location.host}`,
		`SENESCHAL_PAIRING_TOKEN=${c.token}`,
		`SENESCHAL_CORE_FINGERPRINT=${c.fingerprint ?? ""}`,
	].join("\n");
});

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	try {
		data.value = await api<CompanionsOut>("GET", "/companions");
	} catch (err) {
		error.value = message(err);
	}
}

async function pair(): Promise<void> {
	busy.value = true;
	error.value = "";
	const body: NewPairing = { kind: "speaker_id", name: name.value.trim() };
	try {
		created.value = await api<PairingCreated>(
			"POST",
			"/companions/pairings",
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

async function revoke(pairing: Pairing): Promise<void> {
	const question = pairing.local
		? t("companions.confirmRevokeLocal")
		: t("companions.confirmRevoke", { name: pairing.name });
	if (!window.confirm(question)) return;
	error.value = "";
	try {
		await api<null>("DELETE", `/companions/pairings/${pairing.id}`);
		if (created.value?.pairing.id === pairing.id) created.value = null;
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

onMounted(load);
</script>

<template>
	<v-card class="mb-4" :title="t('companions.title')" data-test="speaker-id">
		<v-card-text>
			<v-alert v-if="error" type="error" class="mb-4" :text="error" />
			<template v-if="data">
				<v-alert
					:type="status.type"
					variant="tonal"
					class="mb-4"
					:text="status.text"
					data-test="companion-status"
				/>
				<v-table v-if="pairings.length" density="compact" class="mb-4">
					<thead>
						<tr>
							<th>{{ t("companions.pairing") }}</th>
							<th>{{ t("companions.created") }}</th>
							<th>{{ t("companions.lastUsed") }}</th>
							<th />
						</tr>
					</thead>
					<tbody>
						<tr v-for="pairing in pairings" :key="pairing.id">
							<td>
								{{
									!pairing.local
										? pairing.name
										: pairing.last_used_ms === null
											? t("companions.localReady")
											: t("companions.local")
								}}
							</td>
							<td>{{ formatInstant(pairing.created_ms) }}</td>
							<td>
								{{
									pairing.last_used_ms === null
										? t("companions.never")
										: formatInstant(pairing.last_used_ms)
								}}
							</td>
							<td class="text-right">
								<v-btn
									:icon="mdiDelete"
									:aria-label="t('companions.revoke')"
									variant="text"
									size="small"
									@click="revoke(pairing)"
								/>
							</td>
						</tr>
					</tbody>
				</v-table>
				<v-form class="d-flex align-start ga-4" @submit.prevent="pair">
					<v-text-field
						v-model="name"
						:label="t('companions.name')"
						:hint="t('companions.nameHint')"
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
						{{ t("companions.pair") }}
					</v-btn>
				</v-form>
				<div v-if="created" class="mt-4" data-test="new-pairing">
					<v-alert
						type="info"
						variant="tonal"
						class="mb-2"
						:text="t('companions.showOnce', { name: created.pairing.name })"
					/>
					<pre
						class="text-body-2 pa-2"
						style="white-space: pre-wrap; word-break: break-all"
						>{{ settings }}</pre>
				</div>
			</template>
			<v-progress-linear v-else-if="!error" indeterminate />
		</v-card-text>
	</v-card>
</template>
