<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { SpeechOut } from "../api/types";
import SpeechServers from "../components/SpeechServers.vue";

const { t } = useI18n();
const speech = ref<SpeechOut | null>(null);
const error = ref("");

const colour = { ok: "success", degraded: "warning", down: "error" } as const;

async function load(): Promise<void> {
	try {
		speech.value = await api<SpeechOut>("GET", "/speech");
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

onMounted(() => void load());
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("speech.title") }}</h1>
	<p class="text-body-2 mb-4">{{ t("speech.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="speech">
		<SpeechServers kind="stt" :speech="speech.stt" @saved="load" />
		<SpeechServers kind="tts" :speech="speech.tts" @saved="load" />
		<v-card data-test="speaker-id">
			<v-card-title class="d-flex align-center ga-2">
				{{ t("speech.speakerId") }}
				<v-spacer />
				<v-chip
					v-if="speech.speaker_id"
					:color="colour[speech.speaker_id.state]"
					size="small"
					label
					>{{ t(`health.state.${speech.speaker_id.state}`) }}</v-chip
				>
			</v-card-title>
			<v-card-text>
				<p v-if="speech.speaker_id?.reason">{{ speech.speaker_id.reason }}</p>
				<p v-if="!speech.speaker_id">{{ t("speech.speakerIdNone") }}</p>
				<p class="text-body-2 mt-2">
					<router-link to="/general">{{
						t("speech.pairOnGeneral")
					}}</router-link>
				</p>
			</v-card-text>
		</v-card>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
</template>
