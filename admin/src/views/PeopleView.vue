<script setup lang="ts">
// People and their voices (design 7.3). Enrolment records a few prompted sentences, in the
// browser or said to a satellite; each is embedded by the speaker ID service and only the voice
// profile is kept. Match scores are shown to tune the threshold and margin; audio never is.
import {
	mdiAccountVoice,
	mdiChartLine,
	mdiDelete,
	mdiDownload,
	mdiPencil,
} from "@mdi/js";
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, apiBlob, apiUpload } from "../api/client";
import type {
	DevicesOut,
	EnrolmentStart,
	IdentitySettings,
	PeopleOut,
	Person,
	PersonDraft,
	PersonNeedIn,
	PersonOut,
	SampleOut,
	SatelliteOut,
	Score,
	SkillOut,
	ToolOut,
} from "../api/types";
import { formatInstant } from "../format";
import { useParts } from "../parts";
import { RATE, record, type Recording } from "../recorder";

const { t } = useI18n();
const { partName } = useParts();
/** How often the page asks how an enrolment through a satellite is going. */
const POLL_MS = 2000;
/** The way to enrol that uses this device's microphone, rather than a satellite's. */
const BROWSER = "browser";
const data = ref<PeopleOut | null>(null);
const error = ref("");

// Adding and renaming.
const editing = ref<Person | null>(null);
const naming = ref(false);
const name = ref("");
const child = ref(false);
const dialogError = ref("");

// Enrolment: choosing the way, then recording here or listening through a satellite.
const enrolling = ref<Person | null>(null);
const stage = ref<"choose" | "browser" | "satellite">("choose");
const way = ref(BROWSER);
const password = ref("");
const satellites = ref<SatelliteOut[]>([]);
const recording = ref<Recording | null>(null);
const samples = ref(0);
const satellitePrompt = ref("");
const note = ref("");
const busy = ref(false);
let polling: ReturnType<typeof setInterval> | null = null;
let enrolledBefore: number | null = null;
/** Counts enrolments opened, closed and left, so that what one was still waiting for (the
 * microphone's permission, an answer about a satellite) never reaches the next. */
let enrolment = 0;
let askingMicrophone = false;

// Scores, settings and exports.
const scoring = ref<Person | null>(null);
const scores = ref<Score[]>([]);
const settings = ref<IdentitySettings>({ threshold: 0.45, margin: 0.1 });
const saved = ref(false);
const exporting = ref<string | null>(null);

// What each tool needs of a person (design 7.3).
const skills = ref<SkillOut[]>([]);
const NEEDS = ["none", "any", "voice"] as const;
const needItems = computed(() =>
	NEEDS.map((value) => ({ value, title: t(`people.need.${value}`) })),
);

const ready = computed(() => data.value?.model != null);
const prompt = computed(() => {
	const prompts = data.value?.prompts ?? [];
	return prompts.length ? prompts[samples.value % prompts.length] : "";
});
const satelliteName = computed(
	() => satellites.value.find((s) => s.device_id === way.value)?.name ?? "",
);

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

async function loadTools(): Promise<void> {
	try {
		const found = await api<SkillOut[]>("GET", "/skills");
		// Anyone may call for help, and end a sound.
		skills.value = found
			.filter((s) => s.running)
			.map((s) => ({ ...s, tools: s.tools.filter((tool) => !tool.always) }))
			.filter((s) => s.tools.length)
			.sort((a, b) => partName(a.id).localeCompare(partName(b.id)));
	} catch {
		skills.value = [];
	}
}

/** How many of a skill's requests are not for just anyone, to see while it is folded. */
function asking(skill: SkillOut): number {
	return skill.tools.filter((tool) => tool.person !== "none").length;
}

/** Changes what a tool needs of a person; its own default clears the change. */
async function setNeed(
	tool: ToolOut,
	person: ToolOut["person"],
): Promise<void> {
	error.value = "";
	const body: PersonNeedIn = {
		person: person === tool.person_default ? null : person,
	};
	try {
		await api<null>("PUT", `/tools/${tool.id}/person`, body);
		tool.person = person;
	} catch (err) {
		error.value = message(err);
	}
}

function startNaming(person: Person | null): void {
	editing.value = person;
	name.value = person?.name ?? "";
	child.value = person?.child ?? false;
	dialogError.value = "";
	naming.value = true;
}

async function saveName(): Promise<void> {
	const body: PersonDraft = { name: name.value.trim(), child: child.value };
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

/** Downloads everything kept about a person, their voice profile included (design 13). */
async function exportPerson(person: Person): Promise<void> {
	exporting.value = person.id;
	error.value = "";
	try {
		const blob = await apiBlob("GET", `/people/${person.id}/export`);
		const url = URL.createObjectURL(blob);
		const link = document.createElement("a");
		link.href = url;
		link.download = `person-${person.id}.json`;
		link.click();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
	} catch (err) {
		error.value = message(err);
	} finally {
		exporting.value = null;
	}
}

async function startEnrolling(entry: PersonOut): Promise<void> {
	enrolment += 1;
	enrolling.value = entry.person;
	stage.value = "choose";
	way.value = BROWSER;
	password.value = "";
	samples.value = 0;
	note.value = "";
	dialogError.value = "";
	try {
		satellites.value = (await api<DevicesOut>("GET", "/satellites")).satellites;
	} catch {
		satellites.value = [];
	}
}

/** Starts the enrolment afresh, the way chosen; a child's is confirmed by a password. */
async function begin(): Promise<void> {
	const person = enrolling.value;
	if (person === null) return;
	dialogError.value = "";
	busy.value = true;
	const body: EnrolmentStart = {
		satellite: way.value === BROWSER ? null : way.value,
		password: person.child ? password.value : null,
	};
	try {
		const state = await api<PersonOut>(
			"POST",
			`/people/${person.id}/enrolment/start`,
			body,
		);
		samples.value = state.pending_samples;
		password.value = "";
		if (body.satellite) {
			stage.value = "satellite";
			satellitePrompt.value = state.prompt ?? "";
			enrolledBefore = person.enrolled_ms ?? null;
			polling = setInterval(() => void poll(), POLL_MS);
		} else {
			stage.value = "browser";
		}
	} catch (err) {
		dialogError.value = message(err);
	} finally {
		busy.value = false;
	}
}

function stopPolling(): void {
	if (polling !== null) clearInterval(polling);
	polling = null;
}

/** Follows an enrolment through a satellite, which finishes by itself. */
async function poll(): Promise<void> {
	const person = enrolling.value;
	const mine = enrolment;
	if (person === null) return stopPolling();
	try {
		const latest = await api<PeopleOut>("GET", "/people");
		if (mine !== enrolment || polling === null) return;
		data.value = latest;
	} catch {
		return;
	}
	const current = data.value.people.find((p) => p.person.id === person.id);
	if (current?.enrolling_satellite) {
		samples.value = current.pending_samples;
		satellitePrompt.value = current.prompt ?? "";
		return;
	}
	stopPolling();
	if ((current?.person.enrolled_ms ?? null) !== enrolledBefore) {
		enrolling.value = null;
	} else {
		dialogError.value = t("people.satelliteEnded");
	}
}

async function toggleRecording(): Promise<void> {
	dialogError.value = "";
	if (recording.value === null) {
		if (askingMicrophone) return;
		const mine = enrolment;
		askingMicrophone = true;
		try {
			const started = await record();
			if (mine !== enrolment) return started.cancel(); // closed while the browser asked
			recording.value = started;
			note.value = t("people.listening");
		} catch (err) {
			if (mine === enrolment)
				dialogError.value = t("people.noMicrophone", { reason: message(err) });
		} finally {
			askingMicrophone = false;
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

/** Stops listening, here and for news of a satellite. */
function letGo(): void {
	enrolment += 1;
	stopPolling();
	recording.value?.cancel();
	recording.value = null;
}

async function stopEnrolling(): Promise<void> {
	letGo();
	const person = enrolling.value;
	const started = stage.value !== "choose";
	enrolling.value = null;
	if (person !== null && started) {
		await act(() => api<null>("DELETE", `/people/${person.id}/enrolment`));
	} else {
		await load();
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

onMounted(async () => {
	await Promise.all([load(), loadTools()]);
});
onUnmounted(letGo); // leaving the page must not leave the microphone on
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
					<td>
						{{ entry.person.name }}
						<v-chip
							v-if="entry.person.child"
							size="x-small"
							class="ml-2"
							data-test="child"
							>{{ t("people.child") }}</v-chip
						>
					</td>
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
							:icon="mdiDownload"
							:aria-label="t('people.export')"
							:loading="exporting === entry.person.id"
							variant="text"
							size="small"
							@click="exportPerson(entry.person)"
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

		<v-card v-if="skills.length" class="mb-6" data-test="needs">
			<v-card-title>{{ t("people.needs") }}</v-card-title>
			<v-card-text>
				<p class="text-body-2 mb-4">{{ t("people.needsIntro") }}</p>
				<v-expansion-panels multiple variant="accordion">
					<v-expansion-panel
						v-for="skill in skills"
						:key="skill.id"
						:data-skill="skill.id"
					>
						<v-expansion-panel-title>
							{{ partName(skill.id) }}
							<span
								v-if="asking(skill)"
								class="text-medium-emphasis ml-2"
								data-test="asking"
								>{{ t("people.asking", { n: asking(skill) }) }}</span
							>
						</v-expansion-panel-title>
						<v-expansion-panel-text>
							<div
								v-for="tool in skill.tools"
								:key="tool.id"
								:data-tool="tool.id"
								class="d-flex flex-wrap align-center ga-2 mb-3"
							>
								<div class="need">{{ tool.description || tool.id }}</div>
								<v-select
									:model-value="tool.person"
									:items="needItems"
									:aria-label="
										t('people.needFor', { tool: tool.description || tool.id })
									"
									density="compact"
									hide-details
									style="max-width: 16rem"
									@update:model-value="setNeed(tool, $event)"
								/>
							</div>
						</v-expansion-panel-text>
					</v-expansion-panel>
				</v-expansion-panels>
			</v-card-text>
		</v-card>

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
					<v-checkbox
						v-model="child"
						:label="t('people.child')"
						:hint="t('people.childHint')"
						persistent-hint
						data-test="child-box"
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
				<p v-if="stage !== 'satellite'" class="text-body-2 mb-4">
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
				<template v-if="stage === 'choose'">
					<v-radio-group v-model="way" :label="t('people.how')" data-test="way">
						<v-radio :label="t('people.inBrowser')" value="browser" />
						<v-radio
							v-for="s in satellites"
							:key="s.device_id"
							:label="
								s.online
									? t('people.onSatellite', { name: s.name })
									: t('people.offline', { name: s.name })
							"
							:value="s.device_id"
							:disabled="!s.online"
						/>
					</v-radio-group>
					<v-text-field
						v-if="enrolling.child"
						v-model="password"
						:label="t('people.password')"
						:hint="t('people.childHint')"
						persistent-hint
						type="password"
						autocomplete="current-password"
						data-test="password"
					/>
				</template>
				<template v-else-if="stage === 'satellite'">
					<p class="text-body-2 mb-4">
						{{
							t("people.satelliteIntro", {
								satellite: satelliteName,
								count: data?.satellite_samples ?? 5,
							})
						}}
					</p>
					<v-sheet border rounded class="pa-4 mb-4 text-h6" data-test="prompt">
						{{ satellitePrompt }}
					</v-sheet>
					<span class="text-body-2" data-test="samples">
						{{
							t("people.satelliteProgress", {
								count: samples,
								needed: data?.satellite_samples ?? 5,
							})
						}}
					</span>
				</template>
				<template v-else>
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
					<p v-if="note" class="text-body-2 mt-2" data-test="note">
						{{ note }}
					</p>
				</template>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn @click="stopEnrolling">{{ t("common.cancel") }}</v-btn>
				<v-btn
					v-if="stage === 'choose'"
					color="primary"
					:loading="busy"
					:disabled="enrolling.child && !password"
					data-test="start"
					@click="begin"
				>
					{{ t("people.start") }}
				</v-btn>
				<v-btn
					v-else-if="stage === 'browser'"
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

<style scoped>
.need {
	flex: 1 1 18rem;
}
</style>
