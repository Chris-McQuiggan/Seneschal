<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { SentencesOut } from "../api/types";

/** What is wrong with the sentences, and those kept for tools that are not running. */
const props = defineProps<{ sentences: SentencesOut }>();
const emit = defineEmits<{ saved: [SentencesOut] }>();

const { t } = useI18n();
const error = ref("");

const orphans = computed(() =>
	props.sentences.tools.filter((tool) => tool.module === null),
);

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
	<v-card v-if="sentences.problems.length || orphans.length || error">
		<v-card-text>
			<v-alert v-if="error" type="error" class="mb-3" :text="error" />
			<v-alert
				v-if="sentences.problems.length"
				type="warning"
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
