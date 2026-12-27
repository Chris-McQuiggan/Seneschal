<script setup lang="ts">
import { nextTick, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { api } from "../api/client";
import type { PhrasesOut } from "../api/types";
import HomeAssistantSentences from "../components/HomeAssistantSentences.vue";
import PhraseList from "../components/PhraseList.vue";
import SmallTalkList from "../components/SmallTalkList.vue";
import TrySentence from "../components/TrySentence.vue";

/** What people can say: the administrator's phrases, trying one, and what Home Assistant knows. */
const { t } = useI18n();
const phrases = ref<PhrasesOut | null>(null);
const error = ref("");
const say = ref("");
/** From the Feedback page: a request to try, or to give a meaning. */
const route = useRoute();
const given = (name: string): string => {
	const value = route.query[name];
	return typeof value === "string" ? value : "";
};

function tryExample(example: string): void {
	say.value = example;
	document.querySelector("#try")?.scrollIntoView?.({ behavior: "smooth" });
}

onMounted(async () => {
	try {
		phrases.value = await api<PhrasesOut>("GET", "/phrases");
		if (given("try")) {
			await nextTick();
			tryExample(given("try"));
		}
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
});
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("phrases.title") }}</h1>
	<i18n-t keypath="phrases.intro" tag="p" class="text-body-2 mb-4">
		<template #modules
			><router-link to="/modules">{{
				t("app.nav.modules")
			}}</router-link></template
		>
	</i18n-t>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="phrases">
		<PhraseList
			:phrases="phrases.phrases"
			:start="given('phrase')"
			class="mb-4"
		/>
		<SmallTalkList :languages="phrases.languages" class="mb-4" />
		<TrySentence
			id="try"
			v-model="say"
			:locales="phrases.languages"
			class="mb-4"
		/>
		<HomeAssistantSentences
			:locale="phrases.languages[0] ?? 'en'"
			@say="tryExample"
		/>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
</template>
