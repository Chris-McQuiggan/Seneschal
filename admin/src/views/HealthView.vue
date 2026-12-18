<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { HealthSummary } from "../api/types";
import { restartCore } from "../restart";

const REFRESH_MS = 10_000;
const { t } = useI18n();
const summary = ref<HealthSummary | null>(null);
const error = ref("");
const busy = ref("");
let timer: ReturnType<typeof setInterval> | undefined;

const colour = { ok: "success", degraded: "warning", down: "error" } as const;

const rows = computed(() =>
	Object.entries(summary.value?.components ?? {})
		.filter(
			(entry): entry is [string, NonNullable<(typeof entry)[1]>] =>
				entry[1] !== undefined,
		)
		.map(([name, health]) => ({
			name,
			state: health.state,
			reason: health.reason ?? "",
			restartable: (summary.value?.restartable ?? []).includes(name),
		}))
		.sort((a, b) => a.name.localeCompare(b.name)),
);

async function load(): Promise<void> {
	try {
		summary.value = await api<HealthSummary>("GET", "/health");
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

/** Try a module that failed to start again, without restarting Seneschal. */
async function restartModule(name: string): Promise<void> {
	busy.value = name;
	try {
		summary.value = await api<HealthSummary>(
			"POST",
			`/modules/${encodeURIComponent(name)}/restart`,
		);
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = "";
	}
}

async function restartSeneschal(): Promise<void> {
	if (!window.confirm(t("restart.confirm"))) return;
	busy.value = "seneschal";
	try {
		if (!(await restartCore())) error.value = t("restart.slow");
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = "";
	}
}

onMounted(() => {
	void load();
	timer = setInterval(() => void load(), REFRESH_MS);
});
onBeforeUnmount(() => clearInterval(timer));
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("health.title") }}</h1>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="summary">
		<v-alert
			:type="
				colour[summary.status] === 'success'
					? 'success'
					: colour[summary.status]
			"
			variant="tonal"
			class="mb-4"
			:title="t(`health.status.${summary.status}`)"
			:text="t('health.version', { version: summary.version })"
		/>
		<v-alert
			v-for="notice in summary.notices"
			:key="notice"
			type="warning"
			variant="outlined"
			class="mb-2"
			:text="notice"
		/>
		<v-table density="comfortable">
			<thead>
				<tr>
					<th>{{ t("health.component") }}</th>
					<th>{{ t("health.stateHeader") }}</th>
					<th>{{ t("health.reason") }}</th>
				</tr>
			</thead>
			<tbody>
				<tr v-for="row in rows" :key="row.name">
					<td>
						<code>{{ row.name }}</code>
					</td>
					<td>
						<v-chip :color="colour[row.state]" size="small" label>
							{{ t(`health.state.${row.state}`) }}
						</v-chip>
					</td>
					<td>
						{{ row.reason }}
						<div v-if="row.restartable" class="d-flex ga-2 my-2">
							<v-btn
								size="small"
								:loading="busy === row.name"
								:disabled="busy !== ''"
								data-test="restart-module"
								@click="restartModule(row.name)"
								>{{ t("restart.module") }}</v-btn
							>
							<v-btn
								size="small"
								variant="text"
								:loading="busy === 'seneschal'"
								:disabled="busy !== ''"
								data-test="restart-seneschal"
								@click="restartSeneschal"
								>{{ t("restart.seneschal") }}</v-btn
							>
						</div>
					</td>
				</tr>
			</tbody>
		</v-table>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
</template>
