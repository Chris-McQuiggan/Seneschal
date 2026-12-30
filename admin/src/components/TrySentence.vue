<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { SentenceTryIn, SentenceTryOut } from "../api/types";
import HomeAssistantSays from "./HomeAssistantSays.vue";
import SeveralRequests from "./SeveralRequests.vue";

/** Try a request without running anything. */
const props = defineProps<{ locales: string[] }>();
/** What to try: setting it from outside, such as from an example, tries it. */
const asked = defineModel<string>({ default: "" });

const { t } = useI18n();
const text = ref("");
const locale = ref(props.locales[0] ?? "en");
const result = ref<SentenceTryOut | null>(null);
const busy = ref(false);
const error = ref("");

const best = computed(() => result.value?.matches[0]);
const others = computed(() => result.value?.matches.slice(1) ?? []);
const passedOn = computed(() =>
	result.value?.home_assistant.some((says) => says.status !== "kept"),
);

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

watch(asked, (say) => {
	if (!say) return;
	text.value = say;
	asked.value = "";
	void tryIt();
});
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
					v-if="locales.length > 1"
					v-model="locale"
					:items="locales"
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
				<p v-if="result.meaning">
					{{ t("modules.sentences.meaning", { meaning: result.meaning }) }}
				</p>
				<p v-if="result.ends">
					{{ t(`modules.sentences.ends.${result.ends}`) }}
				</p>
				<p v-if="result.again">
					{{ t(`modules.sentences.again.${best ? "first" : "only"}`) }}
				</p>
				<SeveralRequests
					v-if="result.requests.length"
					:requests="result.requests"
				/>
				<template v-else-if="best">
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
				<p v-else-if="result.home_assistant.length">
					{{ t(`modules.sentences.${passedOn ? "none" : "nothing"}`) }}
					<HomeAssistantSays :says="result.home_assistant" />
				</p>
				<p v-if="result.last_resort" data-test="try-last">
					{{
						t(
							`modules.sentences.${result.home_assistant.length ? "last" : "runs"}`,
							{ tool: result.last_resort },
						)
					}}
				</p>
				<p v-if="others.length">
					{{
						t("modules.sentences.also", {
							tools: others.map((m) => m.tool).join(", "),
						})
					}}
				</p>
			</div>
			<v-alert v-if="error" type="error" class="mt-3" :text="error" />
		</v-card-text>
	</v-card>
</template>

<style scoped>
.text {
	flex: 1 1 18rem;
}
</style>
