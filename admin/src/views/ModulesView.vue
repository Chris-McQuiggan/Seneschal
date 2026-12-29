<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { HealthSummary, ModuleOut, SentencesOut } from "../api/types";
import ModuleSettingsForm from "../components/ModuleSettingsForm.vue";
import SentenceProblems from "../components/SentenceProblems.vue";
import ToolSentences from "../components/ToolSentences.vue";

const { t, te } = useI18n();
const modules = ref<ModuleOut[] | null>(null);
const error = ref("");
const busy = ref("");
/** The modules whose settings are open, and those whose sentences are. */
const open = ref<Set<string>>(new Set());
const reading = ref<Set<string>>(new Set());
/** Null while the module that matches sentences is off. */
const sentences = ref<SentencesOut | null>(null);

function toggled(ids: Set<string>, id: string): Set<string> {
	const next = new Set(ids);
	if (!next.delete(id)) next.add(id);
	return next;
}

function toolsOf(module: string | null): SentencesOut["tools"] {
	return (sentences.value?.tools ?? []).filter((t) => t.module === module);
}

const colour = { ok: "success", degraded: "warning", down: "error" } as const;

const sorted = computed(() =>
	[...(modules.value ?? [])].sort((a, b) => a.id.localeCompare(b.id)),
);

function replace(updated: ModuleOut): void {
	modules.value = (modules.value ?? []).map((m) =>
		m.id === updated.id ? updated : m,
	);
}

async function load(): Promise<void> {
	try {
		modules.value = await api<ModuleOut[]>("GET", "/modules");
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

async function loadSentences(): Promise<void> {
	try {
		sentences.value = await api<SentencesOut>("GET", "/sentences");
	} catch {
		sentences.value = null;
	}
}

/** The skill that hands requests to Home Assistant's agent, which has no agent to fall back to. */
const DELEGATE = "core.skill.homeassistant";

/** What happens while a module is off (design 4.1 and 4.4); empty when nothing is known. */
function whileOff(module: ModuleOut): string {
	const kinds = module.id === DELEGATE ? ["delegate"] : module.kinds;
	const fallback = kinds
		.filter((kind) => te(`modules.fallback.${kind}`))
		.map((kind) => t(`modules.fallback.${kind}`))
		.join("; ");
	return fallback && t("modules.whileOff", { fallback });
}

async function setEnabled(module: ModuleOut, enabled: boolean): Promise<void> {
	if (!enabled) {
		const effect = whileOff(module);
		if (!window.confirm(t("modules.confirmOff", { id: module.id, effect }))) {
			return;
		}
	}
	busy.value = module.id;
	try {
		replace(
			await api<ModuleOut>(
				"PUT",
				`/modules/${encodeURIComponent(module.id)}/enabled`,
				{ enabled },
			),
		);
		error.value = "";
		await loadSentences();
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = "";
	}
}

/** A module saved with other settings may match other sentences. */
function settingsSaved(module: ModuleOut): void {
	replace(module);
	void loadSentences();
}

/** Try a module that failed to start again, without restarting Seneschal. */
async function restart(module: ModuleOut): Promise<void> {
	busy.value = module.id;
	try {
		await api<HealthSummary>(
			"POST",
			`/modules/${encodeURIComponent(module.id)}/restart`,
		);
		await Promise.all([load(), loadSentences()]);
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = "";
	}
}

onMounted(() => {
	void load();
	void loadSentences();
});
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("modules.title") }}</h1>
	<p class="text-body-2 mb-4">{{ t("modules.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="modules">
		<p v-if="sentences" class="text-body-2 mb-4">
			<router-link to="/phrases">{{ t("modules.toPhrases") }}</router-link>
		</p>
		<SentenceProblems
			v-if="sentences"
			:sentences="sentences"
			class="mb-4"
			@saved="sentences = $event"
		/>
		<v-card
			v-for="module in sorted"
			:key="module.id"
			class="mb-4"
			data-test="module"
			:data-module="module.id"
		>
			<v-card-title class="d-flex align-center flex-wrap ga-2">
				<code>{{ module.id }}</code>
				<v-chip
					v-for="kind in module.kinds"
					:key="kind"
					size="small"
					variant="outlined"
					label
					>{{ kind }}</v-chip
				>
				<v-spacer />
				<v-chip
					v-if="module.health"
					:color="colour[module.health.state]"
					size="small"
					label
					>{{ t(`health.state.${module.health.state}`) }}</v-chip
				>
				<v-chip v-else size="small" label>{{ t("modules.off") }}</v-chip>
				<v-switch
					:model-value="module.enabled"
					:label="t('modules.enabled')"
					:loading="busy === module.id"
					:disabled="busy !== ''"
					color="primary"
					density="compact"
					hide-details
					inset
					data-test="enabled"
					@update:model-value="setEnabled(module, Boolean($event))"
				/>
			</v-card-title>
			<v-card-subtitle v-if="module.version">
				{{ t("modules.version", { version: module.version }) }}
			</v-card-subtitle>
			<v-card-text>
				<p v-if="module.health?.reason" class="mb-2">
					{{ module.health.reason }}
				</p>
				<v-btn
					v-if="module.restartable"
					size="small"
					class="mb-2"
					:loading="busy === module.id"
					:disabled="busy !== ''"
					data-test="restart"
					@click="restart(module)"
					>{{ t("restart.module") }}</v-btn
				>
				<p
					v-if="!module.enabled && whileOff(module)"
					class="mb-2"
					data-test="fallback"
				>
					{{ whileOff(module) }}
				</p>
				<dl class="facts">
					<template v-if="module.tools.length || module.runtime_tools">
						<dt>{{ t("modules.tools") }}</dt>
						<dd>
							<span v-for="tool in module.tools" :key="tool.id" class="mr-3">
								<code :title="tool.description">{{ tool.id }}</code>
							</span>
							<span v-if="module.runtime_tools">{{
								t("modules.runtimeTools")
							}}</span>
						</dd>
					</template>
					<dt>{{ t("modules.network") }}</dt>
					<dd>
						<template v-if="module.network.length">
							<code v-for="host in module.network" :key="host" class="mr-3">{{
								host
							}}</code>
						</template>
						<template v-else>{{ t("modules.none") }}</template>
					</dd>
					<template
						v-if="
							module.ha_domains.length ||
							module.ha_actions.length ||
							module.ha_commands.length
						"
					>
						<dt>{{ t("modules.homeAssistant") }}</dt>
						<dd>
							<code
								v-for="item in [
									...module.ha_domains,
									...module.ha_actions,
									...module.ha_commands,
								]"
								:key="item"
								class="mr-3"
								>{{ item }}</code
							>
						</dd>
					</template>
					<template v-if="module.secrets.length">
						<dt>{{ t("modules.secrets") }}</dt>
						<dd>{{ module.secrets.join(", ") }}</dd>
					</template>
					<template v-if="module.resources">
						<dt>{{ t("modules.resources") }}</dt>
						<dd>{{ module.resources }}</dd>
					</template>
					<template v-if="module.locales.length">
						<dt>{{ t("modules.locales") }}</dt>
						<dd>{{ module.locales.join(", ") }}</dd>
					</template>
				</dl>
				<v-btn
					v-if="module.version !== null"
					variant="text"
					class="mt-2 px-0"
					data-test="toggle-settings"
					@click="open = toggled(open, module.id)"
					>{{
						open.has(module.id)
							? t("modules.hideSettings")
							: t("modules.settings")
					}}</v-btn
				>
				<ModuleSettingsForm
					v-if="open.has(module.id)"
					:module-id="module.id"
					class="mt-2"
					@saved="settingsSaved"
				/>
				<template v-if="sentences && toolsOf(module.id).length">
					<div>
						<v-btn
							variant="text"
							class="px-0"
							data-test="toggle-sentences"
							@click="reading = toggled(reading, module.id)"
							>{{
								reading.has(module.id)
									? t("modules.sentences.hide")
									: t("modules.sentences.show")
							}}</v-btn
						>
					</div>
					<template v-if="reading.has(module.id)">
						<ToolSentences
							v-for="tool in toolsOf(module.id)"
							:key="tool.tool"
							:tool="tool"
							:locales="sentences.locales"
							class="mt-2"
							@saved="sentences = $event"
						/>
					</template>
				</template>
			</v-card-text>
		</v-card>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
</template>

<style scoped>
.facts {
	display: grid;
	grid-template-columns: max-content 1fr;
	gap: 0.25rem 1rem;
}
.facts dt {
	font-weight: 500;
}
.facts dd {
	margin: 0;
}
</style>
