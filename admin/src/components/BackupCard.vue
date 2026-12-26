<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, apiBlob, apiForm } from "../api/client";
import type { BackupIn, BackupStatus } from "../api/types";
import { formatInstant } from "../format";
import { restartCore } from "../restart";

const MIN = 10;
const { t } = useI18n();
const status = ref<BackupStatus | null>(null);
const error = ref("");
const busy = ref(false);
const passphrase = ref("");
const repeat = ref("");
const restorePassphrase = ref("");
const archive = ref<File | null>(null);
const archiveInput = ref<HTMLInputElement | null>(null);
const includeVoice = ref(false);
const restarting = ref(false);

const canBackUp = computed(
	() => passphrase.value.length >= MIN && passphrase.value === repeat.value,
);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function run(work: () => Promise<void>): Promise<void> {
	busy.value = true;
	error.value = "";
	try {
		await work();
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}

async function load(): Promise<void> {
	await run(async () => {
		status.value = await api<BackupStatus>("GET", "/backup/restore");
	});
}

async function download(): Promise<void> {
	await run(async () => {
		const body: BackupIn = {
			passphrase: passphrase.value,
			include_voice: includeVoice.value,
		};
		const blob = await apiBlob("POST", "/backup", body);
		const url = URL.createObjectURL(blob);
		const link = document.createElement("a");
		link.href = url;
		link.download = `seneschal-backup-${new Date().toISOString().slice(0, 10)}.zip`;
		link.click();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
		passphrase.value = "";
		repeat.value = "";
	});
}

function choose(event: Event): void {
	archive.value = (event.target as HTMLInputElement).files?.[0] ?? null;
}

async function restore(): Promise<void> {
	let staged = false;
	const file = archive.value;
	if (!file || !window.confirm(t("backup.confirmRestore"))) return;
	await run(async () => {
		const form = new FormData();
		form.append("passphrase", restorePassphrase.value);
		form.append("archive", file);
		status.value = await apiForm<BackupStatus>("POST", "/backup/restore", form);
		staged = true;
		restorePassphrase.value = "";
		archive.value = null;
		// Shown as unchosen too, or choosing the same file again would do nothing.
		if (archiveInput.value) archiveInput.value.value = "";
	});
	if (staged) await offerRestart(); // not for an earlier one, when this one failed
}

async function offerRestart(): Promise<void> {
	if (!status.value?.pending || !window.confirm(t("backup.restartNow"))) return;
	await restart();
}

async function restart(): Promise<void> {
	restarting.value = true;
	await run(async () => {
		if (!(await restartCore())) error.value = t("backup.restartSlow");
	});
	restarting.value = false;
}

async function cancel(): Promise<void> {
	await run(async () => {
		status.value = await api<BackupStatus>("DELETE", "/backup/restore");
	});
}

async function undo(): Promise<void> {
	if (!window.confirm(t("backup.confirmUndo"))) return;
	await run(async () => {
		status.value = await api<BackupStatus>("POST", "/backup/undo");
	});
	await offerRestart();
}

onMounted(load);
</script>

<template>
	<v-card class="mb-4" :title="t('backup.title')">
		<v-card-text>
			<v-alert v-if="error" type="error" class="mb-4" :text="error" />
			<p class="text-body-2 mb-4">{{ t("backup.about") }}</p>
			<v-text-field
				v-model="passphrase"
				:label="t('backup.passphrase')"
				:hint="t('backup.passphraseHint')"
				persistent-hint
				type="password"
				autocomplete="new-password"
				data-test="backup-passphrase"
				class="mb-2"
			/>
			<v-text-field
				v-model="repeat"
				:label="t('backup.repeat')"
				type="password"
				autocomplete="new-password"
				data-test="backup-repeat"
			/>
			<v-checkbox
				v-model="includeVoice"
				:label="t('backup.includeVoice')"
				:hint="t('backup.includeVoiceHint')"
				persistent-hint
				density="compact"
				class="mb-4"
				data-test="include-voice"
			/>
			<v-btn
				:disabled="!canBackUp"
				:loading="busy"
				class="mb-6"
				data-test="download-backup"
				@click="download"
				>{{ t("backup.download") }}</v-btn
			>
			<h3 class="text-subtitle-1 mb-2">{{ t("backup.restoreTitle") }}</h3>
			<v-alert
				v-if="status?.pending"
				type="info"
				variant="tonal"
				class="mb-4"
				data-test="restore-pending"
			>
				{{
					t("backup.pending", {
						made: formatInstant(status.pending.created_ms),
					})
				}}
				<template #append>
					<v-btn
						variant="text"
						:loading="restarting"
						data-test="restart-now"
						@click="restart"
						>{{ t("backup.restart") }}</v-btn
					>
					<v-btn variant="text" data-test="cancel-restore" @click="cancel">{{
						t("common.cancel")
					}}</v-btn>
				</template>
			</v-alert>
			<p class="text-body-2 mb-4">{{ t("backup.restoreAbout") }}</p>
			<input
				ref="archiveInput"
				type="file"
				accept="application/zip,.zip"
				data-test="backup-file"
				class="mb-4"
				@change="choose"
			/>
			<v-text-field
				v-model="restorePassphrase"
				:label="t('backup.passphrase')"
				type="password"
				autocomplete="off"
				data-test="restore-passphrase"
			/>
			<v-btn
				:disabled="!archive || restorePassphrase.length < MIN"
				:loading="busy"
				data-test="restore-backup"
				@click="restore"
				>{{ t("backup.restore") }}</v-btn
			>
			<template v-if="status?.undo && !status.pending">
				<p class="text-body-2 mt-6 mb-2" data-test="undo-available">
					{{
						t("backup.undoAbout", {
							made: formatInstant(status.undo.created_ms),
						})
					}}
				</p>
				<v-btn variant="outlined" data-test="undo-restore" @click="undo">{{
					t("backup.undo")
				}}</v-btn>
			</template>
		</v-card-text>
	</v-card>
</template>
