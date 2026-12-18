<script setup lang="ts">
// People and their voices (design 7.3). Enrolment records a few prompted sentences in the
// browser; each is embedded by the speaker ID service and only the voice profile is kept.
// Match scores are shown to tune the threshold and margin; audio never is.
import { mdiAccountVoice, mdiChartLine, mdiDelete, mdiPencil } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, apiUpload } from "../api/client";
import type {
	IdentitySettings,
	PeopleOut,
	Person,
	PersonDraft,
	PersonOut,
	SampleOut,
	Score,
} from "../api/types";
import { formatInstant } from "../format";
import { RATE, record, type Recording } from "../recorder";

const { t } = useI18n();
/** The number of prompted sentences in the strings, `people.prompts`. */
const PROMPTS = 10;
const data = ref<PeopleOut | null>(null);
const error = ref("");

// Adding and renaming.
const editing = ref<Person | null>(null);
const naming = ref(false);
const name = ref("");
const dialogError = ref("");

// Enrolment.
const enrolling = ref<Person | null>(null);
const recording = ref<Recording | null>(null);
const samples = ref(0);
const note = ref("");
const busy = ref(false);

// Scores and settings.
const scoring = ref<Person | null>(null);
const scores = ref<Score[]>([]);
const settings = ref<IdentitySettings>({ threshold: 0.45, margin: 0.1 });
const saved = ref(false);

const ready = computed(() => data.value?.model != null);
const prompt = computed(() => t(`people.prompts.${samples.value % PROMPTS}`));

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function voiceOf(entry: PersonOut): string {
	const p = entry.person;
	if (entry.needs_enrolment) return t("people.needsEnrolment");
	if (p.model === null || p.model === undefined) return t("people.notEnrolled");
	return t("people.enrolled", {
		count: p.samples,
		date: formatInstant(p.enrolled_ms ?? 0),
	});
}

async function load(): Promise<void> {
	try {
		data.value = await api<PeopleOut>("GET", "/people");
		settings.value = { ...data.value.settings };
	} catch (err) {
		error.value = message(err);
	}
}

function startNaming(person: Person | null): void {
	editing.value = person;
	name.value = person?.name ?? "";
	dialogError.value = "";
	naming.value = true;
}

async function saveName(): Promise<void> {
	const body: PersonDraft = { name: name.value.trim() };
	try {
		if (editing.value)
			await api<Person>("PUT", `/people/${editing.value.id}`, body);
		else await api<Person>("POST", "/people", body);
		naming.value = false;
		await load();
	} catch (err) {
		dialogError.value = message(err);
	}
}

async function remove(person: Person): Promise<void> {
	if (!window.confirm(t("people.confirmDelete", { name: person.name }))) return;
	await act(() => api<null>("DELETE", `/people/${person.id}`));
}

async function forgetVoice(person: Person): Promise<void> {
	if (!window.confirm(t("people.confirmForget", { name: person.name }))) return;
	await act(() => api<Person>("DELETE", `/people/${person.id}/profile`));
}

async function act(work: () => Promise<unknown>): Promise<void> {
	error.value = "";
	try {
		await work();
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

function startEnrolling(entry: PersonOut): void {
	enrolling.value = entry.person;
	samples.value = entry.pending_samples;
	note.value = "";
	dialogError.value = "";
}

async function toggleRecording(): Promise<void> {
	dialogError.value = "";
	if (recording.value === null) {
		try {
			recording.value = await record();
			note.value = t("people.listening");
		} catch (err) {
			dialogError.value = t("people.noMicrophone", { reason: message(err) });
		}
		return;
	}
	const current = recording.value;
	recording.value = null;
	busy.value = true;
	note.value = "";
	try {
		const pcm = await current.stop();
		const person = enrolling.value;
		if (person === null) return;
		const result = await apiUpload<SampleOut>(
			"POST",
			`/people/${person.id}/samples?rate=${RATE}&channels=1`,
			pcm,
		);
		samples.value = result.samples;
		note.value = result.accepted
			? t("people.sampleKept")
			: t("people.sampleTooShort");
	} catch (err) {
		dialogError.value = message(err);
	} finally {
		busy.value = false;
	}
}

async function finish(): Promise<void> {
	const person = enrolling.value;
	if (person === null) return;
	busy.value = true;
	try {
		await api<Person>("POST", `/people/${person.id}/enrolment`);
		enrolling.value = null;
		await load();
	} catch (err) {
		dialogError.value = message(err);
	} finally {
		busy.value = false;
	}
}

async function stopEnrolling(): Promise<void> {
	recording.value?.cancel();
	recording.value = null;
	const person = enrolling.value;
	enrolling.value = null;
	if (person !== null && samples.value > 0) {
		await act(() => api<null>("DELETE", `/people/${person.id}/enrolment`));
	}
}

async function showScores(person: Person): Promise<void> {
	scoring.value = person;
	scores.value = [];
	try {
		scores.value = await api<Score[]>("GET", `/people/${person.id}/scores`);
	} catch (err) {
		error.value = message(err);
		scoring.value = null;
	}
}

async function saveSettings(): Promise<void> {
	saved.value = false;
	error.value = "";
	try {
		settings.value = await api<IdentitySettings>("PUT", "/settings/identity", {
			threshold: Number(settings.value.threshold),
			margin: Number(settings.value.margin),
		});
		saved.value = true;
	} catch (err) {
		error.value = message(err);
	}
}

onMounted(load);
</script>

<template>
	<div class="d-flex align-center mb-4 ga-4">
		<h1 class="text-h5">{{ t("people.title") }}</h1>
		<v-spacer />
		<v-btn color="primary" @click="startNaming(null)">{{
			t("people.add")
		}}</v-btn>
	</div>
	<p class="text-body-2 mb-4">{{ t("people.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="data">
		<v-alert
			v-if="!data.secrets_unlocked"
			type="warning"
			variant="tonal"
			class="mb-4"
			:text="t('people.secretsLocked')"
		/>
		<v-alert
			v-else-if="!ready"
			type="info"
			variant="tonal"
			class="mb-4"
			:text="t('people.notReady')"
			data-test="not-ready"
		/>
		<v-table v-if="data.people.length" class="mb-6">
			<thead>
				<tr>
					<th>{{ t("common.name") }}</th>
					<th>{{ t("people.voice") }}</th>
					<th />
				</tr>
			</thead>
			<tbody>
				<tr v-for="entry in data.people" :key="entry.person.id">
					<td>{{ entry.person.name }}</td>
					<td :class="{ 'text-warning': entry.needs_enrolment }">
						{{ voiceOf(entry) }}
					</td>
					<td class="text-right text-no-wrap">
						<v-btn
							:icon="mdiAccountVoice"
							:aria-label="t('people.enrol')"
							:disabled="!ready || !data.secrets_unlocked"
							variant="text"
							size="small"
							@click="startEnrolling(entry)"
						/>
						<v-btn
							:icon="mdiChartLine"
							:aria-label="t('people.scores')"
							variant="text"
							size="small"
							@click="showScores(entry.person)"
						/>
						<v-btn
							:icon="mdiPencil"
							:aria-label="t('people.rename')"
							variant="text"
							size="small"
							@click="startNaming(entry.person)"
						/>
						<v-btn
							v-if="entry.person.model"
							:aria-label="t('people.forget')"
							variant="text"
							size="small"
							@click="forgetVoice(entry.person)"
						>
							{{ t("people.forget") }}
						</v-btn>
						<v-btn
							:icon="mdiDelete"
							:aria-label="t('common.delete')"
							variant="text"
							size="small"
							@click="remove(entry.person)"
						/>
					</td>
				</tr>
			</tbody>
		</v-table>
		<p v-else class="text-body-2 mb-6">{{ t("people.none") }}</p>

		<v-card :title="t('people.matching')">
			<v-card-text>
				<p class="text-body-2 mb-4">{{ t("people.matchingIntro") }}</p>
				<v-form
					class="d-flex flex-wrap align-start ga-4"
					@submit.prevent="saveSettings"
				>
					<v-text-field
						v-model.number="settings.threshold"
						:label="t('people.threshold')"
						:hint="t('people.thresholdHint')"
						persistent-hint
						type="number"
						min="0"
						max="1"
						step="0.01"
						style="max-width: 16rem"
					/>
					<v-text-field
						v-model.number="settings.margin"
						:label="t('people.margin')"
						:hint="t('people.marginHint')"
						persistent-hint
						type="number"
						min="0"
						max="1"
						step="0.01"
						style="max-width: 16rem"
					/>
					<v-btn type="submit" color="primary" class="mt-2">{{
						t("common.save")
					}}</v-btn>
					<span v-if="saved" class="text-success mt-4">{{
						t("common.saved")
					}}</span>
				</v-form>
			</v-card-text>
		</v-card>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />

	<v-dialog v-model="naming" max-width="420">
		<v-card :title="editing ? t('people.rename') : t('people.add')">
			<v-form @submit.prevent="saveName">
				<v-card-text>
					<v-alert
						v-if="dialogError"
						type="error"
						class="mb-4"
						:text="dialogError"
					/>
					<v-text-field
						v-model="name"
						:label="t('common.name')"
						maxlength="64"
						autofocus
					/>
				</v-card-text>
				<v-card-actions>
					<v-spacer />
					<v-btn @click="naming = false">{{ t("common.cancel") }}</v-btn>
					<v-btn type="submit" color="primary" :disabled="!name.trim()">
						{{ t("common.save") }}
					</v-btn>
				</v-card-actions>
			</v-form>
		</v-card>
	</v-dialog>

	<v-dialog :model-value="enrolling !== null" max-width="560" persistent>
		<v-card
			v-if="enrolling"
			:title="t('people.enrolTitle', { name: enrolling.name })"
		>
			<v-card-text>
				<p class="text-body-2 mb-4">
					{{
						t("people.enrolIntro", {
							min: data?.min_samples ?? 3,
							max: data?.max_samples ?? 10,
						})
					}}
				</p>
				<v-alert
					v-if="dialogError"
					type="error"
					class="mb-4"
					:text="dialogError"
				/>
				<v-sheet border rounded class="pa-4 mb-4 text-h6" data-test="prompt">
					{{ prompt }}
				</v-sheet>
				<div class="d-flex align-center ga-4">
					<v-btn
						:color="recording ? 'error' : 'primary'"
						:loading="busy"
						:disabled="samples >= (data?.max_samples ?? 10)"
						data-test="record"
						@click="toggleRecording"
					>
						{{ recording ? t("people.stop") : t("people.record") }}
					</v-btn>
					<span class="text-body-2" data-test="samples">
						{{
							t("people.samples", {
								count: samples,
								min: data?.min_samples ?? 3,
							})
						}}
					</span>
				</div>
				<p v-if="note" class="text-body-2 mt-2" data-test="note">{{ note }}</p>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn @click="stopEnrolling">{{ t("common.cancel") }}</v-btn>
				<v-btn
					color="primary"
					:disabled="
						samples < (data?.min_samples ?? 3) || recording !== null || busy
					"
					data-test="finish"
					@click="finish"
				>
					{{ t("people.finish") }}
				</v-btn>
			</v-card-actions>
		</v-card>
	</v-dialog>

	<v-dialog
		:model-value="scoring !== null"
		max-width="560"
		@update:model-value="scoring = null"
	>
		<v-card
			v-if="scoring"
			:title="t('people.scoresTitle', { name: scoring.name })"
		>
			<v-card-text>
				<p class="text-body-2 mb-2">{{ t("people.scoresIntro") }}</p>
				<v-table v-if="scores.length" density="compact">
					<thead>
						<tr>
							<th>{{ t("people.when") }}</th>
							<th>{{ t("people.score") }}</th>
							<th>{{ t("people.lead") }}</th>
							<th>{{ t("people.result") }}</th>
						</tr>
					</thead>
					<tbody>
						<tr v-for="s in scores" :key="s.at_ms">
							<td>{{ formatInstant(s.at_ms) }}</td>
							<td>{{ s.score.toFixed(2) }}</td>
							<td>{{ s.margin.toFixed(2) }}</td>
							<td>
								{{
									s.accepted ? t("people.accepted") : t("people.notAccepted")
								}}
							</td>
						</tr>
					</tbody>
				</v-table>
				<p v-else class="text-body-2">{{ t("people.noScores") }}</p>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn @click="scoring = null">{{ t("people.close") }}</v-btn>
			</v-card-actions>
		</v-card>
	</v-dialog>
</template>
