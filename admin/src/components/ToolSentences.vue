<script setup lang="ts">
import { reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	SentencesIn,
	SentencesOut,
	ToolSentences as Tool,
} from "../api/types";
import { useParts } from "../parts";

/** One tool's sentences: those it came with, and the administrator's own, edited here. */
const props = defineProps<{ tool: Tool; locales: string[] }>();
const emit = defineEmits<{ saved: [SentencesOut] }>();

const { t } = useI18n();
const { partName } = useParts();
const drafts = reactive<Record<string, string>>({});
const busy = ref("");
const error = ref("");
const saved = ref("");

function own(locale: string): string {
	return props.tool.groups
		.filter((g) => g.origin === "own" && g.locale === locale)
		.flatMap((g) => g.sentences)
		.join("\n");
}

watch(
	() => props.tool,
	() => {
		for (const locale of props.locales) drafts[locale] = own(locale);
	},
	{ immediate: true },
);

async function save(locale: string): Promise<void> {
	busy.value = locale;
	saved.value = "";
	const given: SentencesIn = {
		sentences: (drafts[locale] ?? "").split("\n").filter((s) => s.trim()),
	};
	try {
		const out = await api<SentencesOut>(
			"PUT",
			`/sentences/${encodeURIComponent(props.tool.tool)}/${locale}`,
			given,
		);
		error.value = "";
		saved.value = locale;
		emit("saved", out);
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = "";
	}
}
</script>

<template>
	<section data-test="tool-sentences" :data-tool="tool.tool">
		<h3 class="text-subtitle-1">
			<code>{{ tool.tool }}</code>
		</h3>
		<p class="text-body-2">{{ tool.description }}</p>
		<v-alert
			v-if="!tool.matched"
			type="info"
			density="compact"
			class="my-2"
			:text="
				t('modules.sentences.unmatched', {
					module: partName('core.intent.templates'),
				})
			"
		/>
		<template v-for="locale in locales" :key="locale">
			<h4 v-if="locales.length > 1" class="text-subtitle-2 mt-2">
				{{ locale }}
			</h4>
			<template
				v-for="group in tool.groups.filter(
					(g) => g.locale === locale && g.origin !== 'own',
				)"
				:key="group.source"
			>
				<p v-if="group.origin === 'file'" class="text-caption mt-2">
					{{ t("modules.sentences.file", { file: group.source }) }}
				</p>
				<ul class="ml-6 my-2">
					<li v-for="sentence in group.sentences" :key="sentence">
						<code>{{ sentence }}</code>
					</li>
				</ul>
			</template>
			<v-textarea
				v-model="drafts[locale]"
				:label="t('modules.sentences.own')"
				:hint="t('modules.sentences.ownHint')"
				persistent-hint
				rows="2"
				auto-grow
				data-test="own"
			/>
			<v-btn
				size="small"
				class="my-2"
				:disabled="drafts[locale] === own(locale)"
				:loading="busy === locale"
				data-test="save-sentences"
				@click="save(locale)"
				>{{ t("modules.sentences.save") }}</v-btn
			>
			<span
				v-if="saved === locale && drafts[locale] === own(locale)"
				role="status"
				class="ml-3 text-body-2"
				>{{ t("modules.sentences.saved") }}</span
			>
		</template>
		<v-alert v-if="error" type="error" density="compact" :text="error" />
	</section>
</template>
