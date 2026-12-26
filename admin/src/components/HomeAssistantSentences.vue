<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { HaSentencesOut } from "../api/types";

/** What Home Assistant understands without being taught: examples first, then every template. */
const props = defineProps<{ locale: string }>();
const emit = defineEmits<{ say: [string] }>();

const { t, te } = useI18n();
const found = ref<HaSentencesOut | null>(null);
const error = ref("");
const every = ref(false);
const search = ref("");

const shown = computed(() => {
	const wanted = search.value.trim().toLowerCase();
	return (found.value?.intents ?? [])
		.map(({ intent, sentences }) => {
			const key = `phrases.intents.${intent}`;
			const title = te(key) ? t(key) : intent;
			const whole = `${title} ${intent}`.toLowerCase().includes(wanted);
			return {
				intent,
				title,
				sentences: whole
					? sentences
					: sentences.filter((s) => s.toLowerCase().includes(wanted)),
			};
		})
		.filter((group) => group.sentences.length);
});

/** Whether Home Assistant is of another release than the sentences are for. */
const differs = computed(() => {
	const running = found.value?.ha_version?.split(".").slice(0, 2).join(".");
	return running !== undefined && running !== found.value?.release;
});

onMounted(async () => {
	try {
		found.value = await api<HaSentencesOut>(
			"GET",
			`/sentences/home-assistant/${props.locale}`,
		);
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
});
</script>

<template>
	<v-card data-test="ha-sentences">
		<v-card-title>{{ t("phrases.ha.title") }}</v-card-title>
		<v-card-text>
			<p class="mb-3">{{ t("phrases.ha.intro") }}</p>
			<v-alert v-if="error" type="error" :text="error" />
			<template v-if="found">
				<p v-if="!found.intents.length">{{ t("phrases.ha.none") }}</p>
				<template v-for="topic in found.topics" :key="topic.topic">
					<h2 class="text-subtitle-1">
						{{ t(`phrases.topics.${topic.topic}`) }}
					</h2>
					<div class="d-flex flex-wrap ga-2 mb-3">
						<v-chip
							v-for="example in topic.examples"
							:key="example.say"
							:title="t('phrases.ha.try')"
							data-test="example"
							@click="emit('say', example.say)"
							>{{ example.say }}</v-chip
						>
					</div>
				</template>
				<template v-if="found.intents.length">
					<v-btn
						variant="text"
						class="px-0"
						data-test="every"
						@click="every = !every"
						>{{ t(every ? "phrases.ha.hide" : "phrases.ha.every") }}</v-btn
					>
					<template v-if="every">
						<p class="text-body-2 my-2">{{ t("phrases.ha.reading") }}</p>
						<p v-if="differs" class="text-body-2 my-2" data-test="differs">
							{{
								t("phrases.ha.differs", {
									release: found.release,
									running: found.ha_version,
								})
							}}
						</p>
						<v-text-field
							v-model="search"
							:label="t('phrases.ha.search')"
							clearable
							hide-details
							class="my-3"
							data-test="search"
							@click:clear="search = ''"
						/>
						<section
							v-for="group in shown"
							:key="group.intent"
							data-test="intent"
						>
							<h3 class="text-subtitle-2 mt-3">{{ group.title }}</h3>
							<ul class="ml-6">
								<li v-for="sentence in group.sentences" :key="sentence">
									<code>{{ sentence }}</code>
								</li>
							</ul>
						</section>
					</template>
				</template>
			</template>
		</v-card-text>
	</v-card>
</template>
