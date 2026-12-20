<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { FoundServer, ServerInfo, SpeechOut } from "../api/types";
import SpeechServers from "../components/SpeechServers.vue";

const { t } = useI18n();
const speech = ref<SpeechOut | null>(null);
const error = ref("");
const sttList = ref<InstanceType<typeof SpeechServers> | null>(null);
const ttsList = ref<InstanceType<typeof SpeechServers> | null>(null);
const found = ref<FoundServer[] | null>(null);
const finding = ref(false);

const colour = { ok: "success", degraded: "warning", down: "error" } as const;

async function load(): Promise<void> {
	try {
		speech.value = await api<SpeechOut>("GET", "/speech");
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

async function find(): Promise<void> {
	finding.value = true;
	try {
		found.value = await api<FoundServer[]>("POST", "/speech/discover");
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		finding.value = false;
	}
}

function programs(info: ServerInfo, kind: "stt" | "tts"): string {
	return (info[kind] ?? []).map((p) => p.name).join(", ");
}

function list(kind: "stt" | "tts") {
	return (kind === "stt" ? sttList : ttsList).value;
}

/** Whether a found server is in the list, by any of its addresses. */
function listed(kind: "stt" | "tts", f: FoundServer): boolean {
	const servers = list(kind)?.servers ?? [];
	return [f.info.uri, ...(f.also ?? [])].some((uri) => servers.includes(uri));
}

onMounted(() => void load());
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("speech.title") }}</h1>
	<p class="text-body-2 mb-4">{{ t("speech.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="speech">
		<v-card class="mb-4" data-test="find">
			<v-card-title>{{ t("speech.find.title") }}</v-card-title>
			<v-card-text>
				<p class="text-body-2 mb-2">{{ t("speech.find.intro") }}</p>
				<v-btn :loading="finding" data-test="find-servers" @click="find">{{
					t("speech.find.button")
				}}</v-btn>
				<p v-if="found && !found.length" class="mt-2" data-test="none-found">
					{{ t("speech.find.none") }}
				</p>
				<v-list v-if="found?.length" density="compact" class="mt-2">
					<v-list-item
						v-for="f in found"
						:key="f.info.uri"
						data-test="found"
						:data-uri="f.info.uri"
					>
						<v-list-item-title class="d-flex align-center flex-wrap ga-2">
							<code>{{ f.info.uri }}</code>
							<v-chip size="x-small" label>{{
								t(`speech.find.source.${f.source}`, { name: f.name })
							}}</v-chip>
						</v-list-item-title>
						<v-list-item-subtitle>
							{{
								[programs(f.info, "stt"), programs(f.info, "tts")]
									.filter(Boolean)
									.join("; ")
							}}
						</v-list-item-subtitle>
						<template #append>
							<template v-for="kind in ['stt', 'tts'] as const" :key="kind">
								<v-btn
									v-if="(f.info[kind] ?? []).length"
									size="small"
									variant="text"
									:disabled="listed(kind, f)"
									:data-test="`add-${kind}`"
									@click="list(kind)?.addServer(f.info.uri)"
									>{{ t(`speech.find.add.${kind}`) }}</v-btn
								>
							</template>
						</template>
					</v-list-item>
				</v-list>
			</v-card-text>
		</v-card>
		<SpeechServers
			ref="sttList"
			kind="stt"
			:speech="speech.stt"
			@saved="load"
		/>
		<SpeechServers
			ref="ttsList"
			kind="tts"
			:speech="speech.tts"
			@saved="load"
		/>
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
