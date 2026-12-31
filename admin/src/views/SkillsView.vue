<script setup lang="ts">
import { mdiChevronDown, mdiChevronRight } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { api } from "../api/client";
import type { HealthSummary, ModuleOut, SentencesOut } from "../api/types";
import ModuleSettingsForm from "../components/ModuleSettingsForm.vue";
import SentenceProblems from "../components/SentenceProblems.vue";
import StateChip from "../components/StateChip.vue";
import ToolSentences from "../components/ToolSentences.vue";
import { isSkill, sentence, useParts } from "../parts";

const { t, te } = useI18n();
const { partName, partDoes } = useParts();
const route = useRoute();
const modules = ref<ModuleOut[] | null>(null);
const error = ref("");
const busy = ref("");
/** The modules that are open, and those whose sentences and technical details are. */
const open = ref<Set<string>>(new Set([route.query.open].flat().map(String)));
const reading = ref<Set<string>>(new Set());
const inside = ref<Set<string>>(new Set());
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

/** Skills first, then what hears, understands and answers. */
const groups = computed(() => {
	const sorted = [...(modules.value ?? [])].sort((a, b) =>
		partName(a.id).localeCompare(partName(b.id)),
	);
	return [
		{ label: "", modules: sorted.filter(isSkill) },
		{
			label: "modules.others",
			modules: sorted.filter((m) => !isSkill(m)),
		},
	].filter((g) => g.modules.length);
});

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
		if (
			!window.confirm(
				t("modules.confirmOff", { id: partName(module.id), effect }),
			)
		) {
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
		<section v-for="group in groups" :key="group.label" class="mb-6">
			<h2 v-if="group.label" class="text-h6 mb-2">{{ t(group.label) }}</h2>
			<v-card>
				<div
					v-for="(module, n) in group.modules"
					:key="module.id"
					data-test="module"
					:data-module="module.id"
				>
					<v-divider v-if="n" />
					<div class="d-flex align-center ga-3 px-4 py-2">
						<button
							type="button"
							class="row"
							:aria-expanded="open.has(module.id)"
							data-test="toggle"
							@click="open = toggled(open, module.id)"
						>
							<v-icon
								:icon="open.has(module.id) ? mdiChevronDown : mdiChevronRight"
							/>
							<span>
								<span class="text-body-1">{{ partName(module.id) }}</span>
								<span
									v-if="partDoes(module.id)"
									class="d-block text-body-2 text-medium-emphasis"
									>{{ partDoes(module.id) }}</span
								>
							</span>
						</button>
						<StateChip
							v-if="module.health && module.health.state !== 'ok'"
							:health="module.health"
						/>
						<v-switch
							:model-value="module.enabled"
							:aria-label="
								t('modules.enabledFor', { name: partName(module.id) })
							"
							:loading="busy === module.id"
							:disabled="busy !== ''"
							color="primary"
							density="compact"
							hide-details
							inset
							class="flex-grow-0 flex-shrink-0"
							data-test="enabled"
							@update:model-value="setEnabled(module, Boolean($event))"
						/>
					</div>
					<div
						v-if="
							module.restartable ||
							(module.health?.reason && module.health.state !== 'ok')
						"
						class="below text-body-2 pb-3"
					>
						<p v-if="module.health?.reason">
							{{ sentence(module.health.reason) }}
						</p>
						<v-btn
							v-if="module.restartable"
							size="small"
							class="mt-2"
							:loading="busy === module.id"
							:disabled="busy !== ''"
							data-test="restart"
							@click="restart(module)"
							>{{ t("restart.module") }}</v-btn
						>
					</div>
					<div
						v-if="open.has(module.id)"
						class="below pb-4"
						data-test="details"
					>
						<p
							v-if="!module.enabled && whileOff(module)"
							class="text-body-2"
							data-test="fallback"
						>
							{{ whileOff(module) }}
						</p>
						<p
							v-else-if="module.health?.reason && module.health.state === 'ok'"
							class="text-body-2"
						>
							{{ sentence(module.health.reason) }}
						</p>
						<ModuleSettingsForm
							v-if="module.version !== null"
							:module-id="module.id"
							class="mt-2"
							@saved="settingsSaved"
						/>
						<template v-if="sentences && toolsOf(module.id).length">
							<div>
								<v-btn
									variant="text"
									class="px-0"
									:aria-expanded="reading.has(module.id)"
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
									class="mt-2 mb-4"
									@saved="sentences = $event"
								/>
							</template>
						</template>
						<div>
							<v-btn
								variant="text"
								class="px-0"
								:aria-expanded="inside.has(module.id)"
								data-test="toggle-inside"
								@click="inside = toggled(inside, module.id)"
								>{{
									inside.has(module.id)
										? t("modules.hideInside")
										: t("modules.inside")
								}}</v-btn
							>
						</div>
						<dl v-if="inside.has(module.id)" class="facts">
							<dt>{{ t("modules.id") }}</dt>
							<dd>
								<code>{{ module.id }}</code>
								<template v-if="module.version">
									({{ t("modules.version", { version: module.version }) }})
								</template>
							</dd>
							<dt>{{ t("modules.kinds") }}</dt>
							<dd>{{ module.kinds.join(", ") }}</dd>
							<template v-if="module.tools.length || module.runtime_tools">
								<dt>{{ t("modules.tools") }}</dt>
								<dd>
									<span
										v-for="tool in module.tools"
										:key="tool.id"
										class="mr-3"
									>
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
									<code
										v-for="host in module.network"
										:key="host"
										class="mr-3"
										>{{ host }}</code
									>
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
					</div>
				</div>
			</v-card>
		</section>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
</template>

<style scoped>
.row {
	border: 0;
	background: none;
	color: inherit;
	font: inherit;
	cursor: pointer;
	display: flex;
	flex: 1 1 auto;
	align-items: center;
	gap: 0.75rem;
	min-width: 0;
	min-height: 3rem;
	text-align: start;
}
.below p {
	margin: 0;
}
.below {
	padding-inline: 3.25rem 1rem;
}
@media (width < 600px) {
	.below {
		padding-inline-start: 1rem;
	}
}
.facts {
	display: grid;
	grid-template-columns: max-content minmax(0, 1fr);
	gap: 0.25rem 1rem;
}
.facts dt {
	font-weight: 500;
}
.facts dd {
	min-width: 0;
	margin: 0;
	overflow-wrap: anywhere;
}
</style>
