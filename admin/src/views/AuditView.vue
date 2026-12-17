<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { AuditEntry } from "../api/types";
import { formatInstant } from "../format";

const { t } = useI18n();
const entries = ref<AuditEntry[]>([]);
const error = ref("");

function detail(entry: AuditEntry): string {
	return Object.entries(entry.detail)
		.map(
			([key, value]) =>
				`${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`,
		)
		.join(", ");
}

onMounted(async () => {
	try {
		entries.value = await api<AuditEntry[]>("GET", "/audit?limit=500");
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
});
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("audit.title") }}</h1>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<v-table density="compact">
		<thead>
			<tr>
				<th>{{ t("audit.when") }}</th>
				<th>{{ t("audit.who") }}</th>
				<th>{{ t("audit.what") }}</th>
				<th>{{ t("audit.detail") }}</th>
			</tr>
		</thead>
		<tbody>
			<tr v-for="(entry, i) in entries" :key="`${entry.at_ms}-${i}`">
				<td class="text-no-wrap">{{ formatInstant(entry.at_ms) }}</td>
				<td>{{ entry.actor }}</td>
				<td>
					<code>{{ entry.action }}</code>
				</td>
				<td>{{ detail(entry) }}</td>
			</tr>
		</tbody>
	</v-table>
</template>
