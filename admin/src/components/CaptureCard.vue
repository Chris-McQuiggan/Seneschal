<script setup lang="ts">
// Debug capture (design 13): off unless turned on here, and warned of on every page while on.
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import { capture, loadCapture, saveCapture } from "../capture";

const emit = defineEmits<{ cleared: [] }>();
const { t } = useI18n();
const enabled = ref(false);
const hours = ref(24);
const ready = ref(false);
const error = ref("");
const done = ref("");
const busy = ref(false);
const confirming = ref(false);

function take(): void {
	enabled.value = capture.settings?.enabled ?? false;
	hours.value = capture.settings?.hours ?? 24;
}

async function run(work: () => Promise<void>, said = ""): Promise<void> {
	busy.value = true;
	error.value = "";
	done.value = "";
	try {
		await work();
		done.value = said;
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

const save = (): Promise<void> =>
	run(async () => {
		await saveCapture({ enabled: enabled.value, hours: Number(hours.value) });
		take();
	}, t("common.saved"));

const clear = (): Promise<void> =>
	run(async () => {
		confirming.value = false;
		await api<void>("DELETE", "/captures");
		emit("cleared");
	}, t("capture.cleared"));

onMounted(() =>
	run(async () => {
		await loadCapture();
		take();
		ready.value = true;
	}),
);
</script>

<template>
	<v-card class="mb-4" :title="t('capture.title')" data-test="capture">
		<v-card-text>
			<p class="text-body-2 mb-4">{{ t("capture.intro") }}</p>
			<v-alert v-if="error" type="error" class="mb-4" :text="error" />
			<div v-if="ready" class="d-flex flex-wrap align-center ga-6">
				<v-switch
					v-model="enabled"
					:label="t('capture.enabled')"
					color="warning"
					hide-details
					data-test="capture-enabled"
				/>
				<v-text-field
					v-model.number="hours"
					type="number"
					min="1"
					max="168"
					:label="t('capture.keep')"
					:suffix="t('capture.hours')"
					:hint="t('capture.keepHint')"
					persistent-hint
					style="max-width: 16rem"
					data-test="capture-hours"
				/>
			</div>
		</v-card-text>
		<v-card-actions>
			<v-btn
				color="primary"
				:loading="busy"
				:disabled="!ready"
				data-test="save-capture"
				@click="save"
			>
				{{ t("common.save") }}
			</v-btn>
			<v-btn
				color="error"
				:disabled="busy"
				data-test="clear-captures"
				@click="confirming = true"
			>
				{{ t("capture.clear") }}
			</v-btn>
			<span v-if="done" class="text-success">{{ done }}</span>
		</v-card-actions>
		<v-dialog v-model="confirming" max-width="480">
			<v-card :title="t('capture.clear')">
				<v-card-text>{{ t("capture.clearConfirm") }}</v-card-text>
				<v-card-actions>
					<v-spacer />
					<v-btn @click="confirming = false">{{ t("common.cancel") }}</v-btn>
					<v-btn color="error" data-test="confirm-clear" @click="clear">
						{{ t("common.delete") }}
					</v-btn>
				</v-card-actions>
			</v-card>
		</v-dialog>
	</v-card>
</template>
