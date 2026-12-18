<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, apiBlob } from "../api/client";
import type {
	JsonValue,
	SettingsCheckOut,
	SettingsImported,
	SettingsImportIn,
} from "../api/types";

const emit = defineEmits<{ applied: [] }>();
const { t } = useI18n();
const error = ref("");
const busy = ref(false);
const pending = ref<{ document: JsonValue; check: SettingsCheckOut } | null>(
	null,
);
const applied = ref<string[] | null>(null);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function shown(value: unknown): string {
	return value === null || value === undefined
		? t("settingsTransfer.unset")
		: JSON.stringify(value);
}

async function exportSettings(): Promise<void> {
	error.value = "";
	try {
		const blob = await apiBlob("GET", "/settings/export");
		const url = URL.createObjectURL(blob);
		const link = document.createElement("a");
		link.href = url;
		link.download = "seneschal-settings.json";
		link.click();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
	} catch (err) {
		error.value = message(err);
	}
}

async function choose(event: Event): Promise<void> {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0];
	input.value = "";
	if (!file) return;
	error.value = "";
	applied.value = null;
	pending.value = null;
	let document: JsonValue;
	try {
		document = JSON.parse(await file.text()) as JsonValue;
	} catch {
		error.value = t("settingsTransfer.notJson");
		return;
	}
	try {
		const check = await api<SettingsCheckOut>(
			"POST",
			"/settings/import/check",
			{ document },
		);
		pending.value = { document, check };
	} catch (err) {
		error.value = message(err);
	}
}

async function apply(): Promise<void> {
	if (!pending.value) return;
	busy.value = true;
	error.value = "";
	const body: SettingsImportIn = {
		document: pending.value.document,
		base: pending.value.check.base,
	};
	try {
		const out = await api<SettingsImported>("POST", "/settings/import", body);
		applied.value = out.sections;
		pending.value = null;
		emit("applied");
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}
</script>

<template>
	<v-card class="mb-4" :title="t('settingsTransfer.title')">
		<v-card-text>
			<p class="text-body-2 mb-4">{{ t("settingsTransfer.about") }}</p>
			<v-alert v-if="error" type="error" class="mb-4" :text="error" />
			<div class="d-flex ga-2 mb-4">
				<v-btn data-test="export-settings" @click="exportSettings">{{
					t("settingsTransfer.export")
				}}</v-btn>
				<v-btn tag="label" data-test="import-settings">
					{{ t("settingsTransfer.import") }}
					<input
						type="file"
						data-test="settings-file"
						accept="application/json,.json"
						hidden
						@change="choose"
					/>
				</v-btn>
			</div>
			<template v-if="pending">
				<p
					v-if="pending.check.changes.length === 0"
					class="text-body-2"
					data-test="no-changes"
				>
					{{ t("settingsTransfer.noChanges") }}
				</p>
				<template v-else>
					<p class="text-body-2 mb-2">{{ t("settingsTransfer.changes") }}</p>
					<v-table density="compact" class="mb-4" data-test="changes">
						<thead>
							<tr>
								<th>{{ t("settingsTransfer.setting") }}</th>
								<th>{{ t("settingsTransfer.before") }}</th>
								<th>{{ t("settingsTransfer.after") }}</th>
							</tr>
						</thead>
						<tbody>
							<tr
								v-for="c in pending.check.changes"
								:key="`${c.section}/${c.path}`"
							>
								<td>
									<code>{{
										c.path ? `${c.section}: ${c.path}` : c.section
									}}</code>
								</td>
								<td>{{ shown(c.before) }}</td>
								<td>{{ shown(c.after) }}</td>
							</tr>
						</tbody>
					</v-table>
					<div class="d-flex ga-2">
						<v-btn
							color="primary"
							:loading="busy"
							data-test="apply-settings"
							@click="apply"
							>{{ t("settingsTransfer.apply") }}</v-btn
						>
						<v-btn variant="text" @click="pending = null">{{
							t("common.cancel")
						}}</v-btn>
					</div>
				</template>
			</template>
			<p v-if="applied" class="text-success" data-test="applied">
				{{
					applied.length
						? t("settingsTransfer.applied", { sections: applied.join(", ") })
						: t("settingsTransfer.noChanges")
				}}
			</p>
		</v-card-text>
	</v-card>
</template>
