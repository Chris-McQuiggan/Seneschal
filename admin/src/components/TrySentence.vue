<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { SentencesOut, SentenceTryIn, SentenceTryOut } from "../api/types";

/** Try a sentence without running anything; and what is wrong with the sentences, if anything. */
const props = defineProps<{ sentences: SentencesOut }>();
const emit = defineEmits<{ saved: [SentencesOut] }>();

const { t } = useI18n();
const text = ref("");
const locale = ref(
	props.sentences.locales.includes("en")
		? "en"
		: (props.sentences.locales[0] ?? "en"),
);
const result = ref<SentenceTryOut | null>(null);
const busy = ref(false);
const error = ref("");

const orphans = computed(() =>
	props.sentences.tools.filter((tool) => tool.module === null),
);
const best = computed(() => result.value?.matches[0]);
const others = computed(() => result.value?.matches.slice(1) ?? []);

async function tryIt(): Promise<void> {
	if (!text.value.trim()) return;
	busy.value = true;
	const given: SentenceTryIn = { text: text.value, locale: locale.value };
	try {
		result.value = await api<SentenceTryOut>("POST", "/sentences/try", given);
		error.value = "";
	} catch (err) {
		result.value = null;
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

async function remove(tool: string, from: string): Promise<void> {
	try {
		const path = `/sentences/${encodeURIComponent(tool)}/${from}`;
		emit("saved", await api<SentencesOut>("PUT", path, { sentences: [] }));
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}
</script>

<template>
	<v-card data-test="try">
		<v-card-title>{{ t("modules.sentences.title") }}</v-card-title>
		<v-card-text>
			<p class="mb-3">{{ t("modules.sentences.intro") }}</p>
			<v-form
				class="d-flex align-center flex-wrap ga-3"
				@submit.prevent="tryIt"
			>
				<v-text-field
					v-model="text"
					:label="t('modules.sentences.text')"
					hide-details
					maxlength="500"
					class="text"
					data-test="try-text"
					@update:model-value="result = null"
				/>
				<v-select
					v-if="sentences.locales.length > 1"
					v-model="locale"
					:items="sentences.locales"
					:label="t('modules.locales')"
					hide-details
					max-width="8rem"
				/>
				<v-btn type="submit" :loading="busy" data-test="try-button">{{
					t("modules.sentences.try")
				}}</v-btn>
			</v-form>
			<div v-if="result" role="status" class="mt-3" data-test="try-result">
				<p v-if="result.person">
					{{ t("modules.sentences.speaker", { person: result.person }) }}
				</p>
				<template v-if="best">
					<i18n-t keypath="modules.sentences.runs" tag="p">
						<template #tool
							><code>{{ best.tool }}</code></template
						>
					</i18n-t>
					<ul class="ml-6">
						<li v-for="(value, name) in best.arguments" :key="name">
							{{ t("modules.sentences.with", { name, value: String(value) }) }}
						</li>
					</ul>
				</template>
				<p v-else>{{ t("modules.sentences.none") }}</p>
				<p v-if="others.length">
					{{
						t("modules.sentences.also", {
							tools: others.map((m) => m.tool).join(", "),
						})
					}}
				</p>
			</div>
			<v-alert v-if="error" type="error" class="mt-3" :text="error" />
			<v-alert
				v-if="sentences.problems.length"
				type="warning"
				class="mt-3"
				data-test="sentence-problems"
			>
				{{ t("modules.sentences.problems") }}
				<ul class="ml-6">
					<li v-for="problem in sentences.problems" :key="problem">
						{{ problem }}
					</li>
				</ul>
			</v-alert>
			<div v-if="orphans.length" class="mt-4" data-test="orphans">
				<h2 class="text-subtitle-1">{{ t("modules.sentences.orphans") }}</h2>
				<p class="text-body-2">{{ t("modules.sentences.orphansHint") }}</p>
				<template v-for="tool in orphans" :key="tool.tool">
					<p
						v-for="group in tool.groups"
						:key="group.source + group.locale"
						class="mt-2"
					>
						<code>{{ tool.tool }}</code>
						({{ group.locale }}): {{ group.sentences.join("; ") }}
						<v-btn
							v-if="group.origin === 'own'"
							size="small"
							variant="text"
							data-test="remove-orphan"
							@click="remove(tool.tool, group.locale)"
							>{{ t("modules.sentences.remove") }}</v-btn
						>
						<span v-else>{{
							t("modules.sentences.file", { file: group.source })
						}}</span>
					</p>
				</template>
			</div>
		</v-card-text>
	</v-card>
</template>

<style scoped>
.text {
	flex: 1 1 18rem;
}
</style>
