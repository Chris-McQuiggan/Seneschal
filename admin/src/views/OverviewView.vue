<script setup lang="ts">
// What needs attention, in plain words, with where to put it right. Everything else is folded.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { CharacterOut, HealthSummary } from "../api/types";
import StateChip from "../components/StateChip.vue";
import UpdatesCard from "../components/UpdatesCard.vue";
import { isCharacter, pageOf, sentence, useParts } from "../parts";
import { restartCore } from "../restart";

const REFRESH_MS = 10_000;
const { t } = useI18n();
const { partName } = useParts();
const summary = ref<HealthSummary | null>(null);
const characters = ref<Record<string, string>>({});
const error = ref("");
const busy = ref("");
const showParts = ref(false);
const showVersion = ref(false);
let timer: ReturnType<typeof setInterval> | undefined;

function nameOf(id: string): string {
	return isCharacter(id)
		? (characters.value[id.slice("character.".length)] ?? id)
		: partName(id);
}

const parts = computed(() => {
	const components = summary.value?.components ?? {};
	return Object.entries(components)
		.filter(
			(entry): entry is [string, NonNullable<(typeof entry)[1]>] =>
				entry[1] !== undefined,
		)
		.map(([id, health]) => ({
			id,
			name: nameOf(id),
			health,
			state: health.state,
			reason: sentence(health.reason ?? ""),
			needsSetup: health.needs_setup ?? false,
			because: health.because ?? "",
			restartable: (summary.value?.restartable ?? []).includes(id),
		}))
		.sort((a, b) => a.name.localeCompare(b.name));
});

type Part = (typeof parts.value)[number];

function titleOf(part: Part): string {
	const kind = part.needsSetup ? "needsSetup" : part.state;
	if (isCharacter(part.id)) {
		return t(`overview.character.${kind}`, { name: part.name });
	}
	const name = part.id.includes(".skill.")
		? t("overview.skill", { name: part.name })
		: part.name;
	return t(`overview.part.${kind}`, { name });
}

/** What does not work, worst first; what only waits for another part is told with that one. */
const problems = computed(() => {
	const wrong = parts.value.filter((p) => p.state !== "ok");
	const ids = new Set(wrong.map((p) => p.id));
	const waits = (p: Part) => p.because !== "" && ids.has(p.because);
	return wrong
		.filter((p) => !waits(p))
		.map((p) => ({
			...p,
			title: titleOf(p),
			page: pageOf(p.id, p.needsSetup),
			waiting: wrong
				.filter((o) => o.because === p.id)
				.map((o) => o.name)
				.join(", "),
		}))
		.sort((a, b) => Number(b.state === "down") - Number(a.state === "down"));
});

async function load(): Promise<void> {
	try {
		summary.value = await api<HealthSummary>("GET", "/health");
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

async function loadCharacters(): Promise<void> {
	try {
		const all = await api<CharacterOut[]>("GET", "/characters");
		characters.value = Object.fromEntries(
			all.map((c) => [c.character.id, c.character.name]),
		);
	} catch {
		characters.value = {};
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
	void loadCharacters();
	timer = setInterval(() => void load(), REFRESH_MS);
});
onBeforeUnmount(() => clearInterval(timer));
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("overview.title") }}</h1>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="summary">
		<v-alert
			v-if="!problems.length"
			type="success"
			variant="tonal"
			class="mb-4"
			:title="t('overview.allWell')"
			data-test="all-well"
		/>
		<template v-else>
			<p class="text-body-1 mb-3">{{ t("overview.attention") }}</p>
			<v-alert
				v-for="part in problems"
				:key="part.id"
				:type="
					part.needsSetup ? 'info' : part.state === 'down' ? 'error' : 'warning'
				"
				variant="tonal"
				class="mb-3"
				data-test="problem"
				:data-part="part.id"
			>
				<div class="text-body-1 text-high-emphasis">
					{{ part.title }}
					<router-link v-if="part.page" :to="part.page">{{
						part.needsSetup ? t("overview.setUp") : t("overview.look")
					}}</router-link>
				</div>
				<p
					v-if="part.reason && !part.needsSetup"
					class="text-body-2 text-high-emphasis mt-1"
				>
					{{ part.reason }}
				</p>
				<p
					v-if="part.waiting"
					class="text-body-2 text-high-emphasis mt-1"
					data-test="waiting"
				>
					{{ t("overview.waiting", { names: part.waiting }) }}
				</p>
				<div v-if="part.restartable" class="d-flex flex-wrap ga-2 mt-2">
					<v-btn
						size="small"
						:loading="busy === part.id"
						:disabled="busy !== ''"
						data-test="restart-module"
						@click="restartModule(part.id)"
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
			</v-alert>
		</template>
		<v-alert
			v-for="notice in summary.notices"
			:key="notice"
			type="info"
			variant="outlined"
			class="mb-3"
			:text="notice"
		/>
		<div class="d-flex flex-wrap ga-2 mt-4">
			<v-btn
				variant="text"
				:aria-expanded="showParts"
				data-test="toggle-parts"
				@click="showParts = !showParts"
				>{{
					showParts ? t("overview.hideParts") : t("overview.showParts")
				}}</v-btn
			>
			<v-btn
				variant="text"
				:aria-expanded="showVersion"
				data-test="toggle-version"
				@click="showVersion = !showVersion"
				>{{ t("overview.version", { version: summary.version }) }}</v-btn
			>
		</div>
		<v-card v-if="showParts" class="mt-2" data-test="parts">
			<v-list lines="two">
				<v-list-item
					v-for="part in parts"
					:key="part.id"
					data-test="part"
					:data-part="part.id"
				>
					<div class="d-flex align-center justify-space-between ga-2">
						<span>{{ part.name }}</span>
						<StateChip :health="part.health" />
					</div>
					<code class="text-caption text-medium-emphasis">{{ part.id }}</code>
					<div v-if="part.reason" class="text-body-2 text-medium-emphasis">
						{{ part.reason }}
					</div>
				</v-list-item>
			</v-list>
		</v-card>
		<UpdatesCard v-if="showVersion" class="mt-2" />
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
</template>
