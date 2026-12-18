<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, apiBlob } from "../api/client";
import { restartCore } from "../restart";
import type {
	JsonValue,
	SettingsCheckOut,
	SettingsImported,
	SettingsImportIn,
	SettingsSectionCheck,
} from "../api/types";

const emit = defineEmits<{ applied: [] }>();
const { t } = useI18n();
const error = ref("");
const busy = ref(false);
const pending = ref<{
	document: JsonValue;
	check: SettingsCheckOut;
} | null>(null);
/** Sections the administrator chose not to apply. */
const skipped = reactive(new Set<string>());
const editing = reactive({ section: "", text: "", error: "" });
const result = ref<SettingsImported | null>(null);

const chosen = computed(() =>
	(pending.value?.check.sections ?? [])
		.filter((s) => s.status === "changed" && !skipped.has(s.section))
		.map((s) => s.section),
);
const withProblems = computed(() =>
	(pending.value?.check.sections ?? []).some(
		(s) => s.status === "invalid" || s.status === "unknown",
	),
);
const anyChanged = computed(() =>
	(pending.value?.check.sections ?? []).some((s) => s.status === "changed"),
);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function shown(value: unknown): string {
	return value === null || value === undefined
		? t("settingsTransfer.unset")
		: JSON.stringify(value);
}

type JsonObject = { [key: string]: JsonValue };

function isObject(value: unknown): value is JsonObject {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The file's settings sections; the dry run has already refused a file without them. */
function settingsOf(document: JsonValue | undefined): JsonObject {
	const settings = isObject(document) ? document.settings : undefined;
	return isObject(settings) ? settings : {};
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

/** The dry run: nothing changes until the administrator applies what it shows. */
async function dryRun(document: JsonValue): Promise<boolean> {
	try {
		const check = await api<SettingsCheckOut>(
			"POST",
			"/settings/import/check",
			{ document },
		);
		pending.value = { document, check };
		return true;
	} catch (err) {
		error.value = message(err);
		return false;
	}
}

async function choose(event: Event): Promise<void> {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0];
	input.value = "";
	if (!file) return;
	error.value = "";
	result.value = null;
	pending.value = null;
	skipped.clear();
	editing.section = "";
	let parsed: JsonValue;
	try {
		parsed = JSON.parse(await file.text()) as JsonValue;
	} catch {
		error.value = t("settingsTransfer.notJson");
		return;
	}
	await dryRun(parsed);
}

function toggle(section: string, on: boolean | null): void {
	if (on) skipped.delete(section);
	else skipped.add(section);
}

function startEdit(section: string): void {
	const value = settingsOf(pending.value?.document)[section];
	editing.section = section;
	editing.text = JSON.stringify(value ?? {}, null, 2);
	editing.error = "";
}

async function saveEdit(): Promise<void> {
	if (!pending.value) return;
	let value: JsonValue;
	try {
		value = JSON.parse(editing.text) as JsonValue;
	} catch {
		editing.error = t("settingsTransfer.notJson");
		return;
	}
	const current = pending.value.document;
	const document: JsonValue = {
		...(isObject(current) ? current : {}),
		settings: { ...settingsOf(current), [editing.section]: value },
	};
	error.value = "";
	busy.value = true;
	try {
		if (await dryRun(document)) editing.section = "";
	} finally {
		busy.value = false;
	}
}

function statusColour(status: SettingsSectionCheck["status"]): string {
	return status === "changed"
		? "primary"
		: status === "unchanged"
			? "default"
			: "error";
}

async function apply(): Promise<void> {
	if (!pending.value) return;
	busy.value = true;
	error.value = "";
	const body: SettingsImportIn = {
		document: pending.value.document,
		base: pending.value.check.base,
		sections: chosen.value,
	};
	try {
		result.value = await api<SettingsImported>(
			"POST",
			"/settings/import",
			body,
		);
		pending.value = null;
		emit("applied");
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
	if (result.value?.failed.length && window.confirm(t("restart.afterImport")))
		await restart();
}

/** Sections that could not be put to use take effect when Seneschal restarts. */
async function restart(): Promise<void> {
	busy.value = true;
	try {
		if (!(await restartCore())) error.value = t("restart.slow");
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
				<p class="text-body-2 mb-2">{{ t("settingsTransfer.dryRun") }}</p>
				<p
					v-if="!anyChanged && !withProblems"
					class="text-body-2"
					data-test="no-changes"
				>
					{{ t("settingsTransfer.noChanges") }}
				</p>
				<p
					v-if="withProblems"
					class="text-body-2 mb-2"
					data-test="problems-note"
				>
					{{ t("settingsTransfer.problemsNote") }}
				</p>
				<v-card
					v-for="s in pending.check.sections.filter(
						(x) => x.status !== 'unchanged',
					)"
					:key="s.section"
					variant="outlined"
					class="mb-3"
					:data-test="`section-${s.section}`"
				>
					<v-card-item>
						<div class="d-flex align-center ga-2 flex-wrap">
							<v-checkbox-btn
								:model-value="s.status === 'changed' && !skipped.has(s.section)"
								:disabled="s.status !== 'changed'"
								:aria-label="
									t('settingsTransfer.importSection', { section: s.section })
								"
								data-test="choose-section"
								@update:model-value="toggle(s.section, $event)"
							/>
							<code>{{ s.section }}</code>
							<v-chip size="small" :color="statusColour(s.status)">{{
								t(`settingsTransfer.status.${s.status}`)
							}}</v-chip>
							<v-spacer />
							<v-btn
								v-if="s.status !== 'unknown' && editing.section !== s.section"
								size="small"
								variant="text"
								data-test="edit-section"
								@click="startEdit(s.section)"
								>{{ t("settingsTransfer.edit") }}</v-btn
							>
						</div>
					</v-card-item>
					<v-card-text>
						<ul v-if="s.problems.length" class="mb-2" data-test="problems">
							<li v-for="p in s.problems" :key="`${p.path}/${p.message}`">
								<code v-if="p.path">{{ p.path }}</code
								>{{ p.path ? ": " : "" }}{{ p.message }}
							</li>
						</ul>
						<v-table
							v-if="s.changes.length"
							density="compact"
							data-test="changes"
						>
							<thead>
								<tr>
									<th>{{ t("settingsTransfer.setting") }}</th>
									<th>{{ t("settingsTransfer.before") }}</th>
									<th>{{ t("settingsTransfer.after") }}</th>
								</tr>
							</thead>
							<tbody>
								<tr v-for="c in s.changes" :key="c.path">
									<td>
										<code>{{ c.path || s.section }}</code>
									</td>
									<td>{{ shown(c.before) }}</td>
									<td>{{ shown(c.after) }}</td>
								</tr>
							</tbody>
						</v-table>
						<template v-if="editing.section === s.section">
							<v-textarea
								v-model="editing.text"
								class="mt-2"
								:label="t('settingsTransfer.editLabel')"
								:error-messages="editing.error"
								auto-grow
								spellcheck="false"
								data-test="section-json"
							/>
							<div class="d-flex ga-2">
								<v-btn
									size="small"
									color="primary"
									:loading="busy"
									data-test="save-section"
									@click="saveEdit"
									>{{ t("settingsTransfer.checkAgain") }}</v-btn
								>
								<v-btn
									size="small"
									variant="text"
									@click="editing.section = ''"
									>{{ t("common.cancel") }}</v-btn
								>
							</div>
						</template>
					</v-card-text>
				</v-card>
				<div class="d-flex ga-2">
					<v-btn
						v-if="anyChanged"
						color="primary"
						:loading="busy"
						:disabled="chosen.length === 0"
						data-test="apply-settings"
						@click="apply"
						>{{ t("settingsTransfer.apply", chosen.length) }}</v-btn
					>
					<v-btn variant="text" @click="pending = null">{{
						t("common.cancel")
					}}</v-btn>
				</div>
			</template>
			<template v-if="result">
				<p class="text-success" data-test="applied">
					{{
						result.sections.length
							? t("settingsTransfer.applied", {
									sections: result.sections.join(", "),
								})
							: t("settingsTransfer.noChanges")
					}}
				</p>
				<v-alert
					v-for="f in result.failed"
					:key="f.section"
					type="warning"
					class="mt-2"
					data-test="failed"
					:text="t('settingsTransfer.failed', f)"
				/>
				<v-btn
					v-if="result.failed.length"
					class="mt-2"
					:loading="busy"
					data-test="restart-seneschal"
					@click="restart"
					>{{ t("restart.seneschal") }}</v-btn
				>
			</template>
		</v-card-text>
	</v-card>
</template>
