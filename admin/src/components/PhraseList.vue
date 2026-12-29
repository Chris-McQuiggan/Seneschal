<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	MeaningIn,
	MeaningOut,
	PhraseIn,
	PhrasesIn,
	PhrasesOut,
} from "../api/types";
import HomeAssistantSays from "./HomeAssistantSays.vue";

/** The administrator's phrases: "when someone says this, treat it as that". `start` begins a new
 * one with those words. */
const props = defineProps<{ phrases: PhraseIn[]; start?: string }>();

interface Row {
	id: number;
	/** One way to say it per line. */
	says: string;
	means: string;
	/** What the meaning would do, and the meaning that was asked about. */
	check: MeaningOut | null;
	checked: string;
}

const { t } = useI18n();
let next = 0;
const rows = ref<Row[]>(props.phrases.map(row));
if (props.start) rows.value.push(row({ says: [props.start], means: "" }));
const stored = ref(JSON.stringify(props.phrases));
const busy = ref(false);
const saved = ref(false);
const error = ref("");

function row(phrase: PhraseIn): Row {
	return reactive({
		id: next++,
		says: phrase.says.join("\n"),
		means: phrase.means,
		check: null,
		checked: "",
	});
}

/** The rows as they are saved; one left empty is dropped. */
const drafts = computed<PhraseIn[]>(() =>
	rows.value
		.filter((r) => r.says.trim() || r.means.trim())
		.map((r) => ({
			says: r.says
				.split("\n")
				.map((s) => s.trim())
				.filter(Boolean),
			means: r.means.trim(),
		})),
);
const changed = computed(() => JSON.stringify(drafts.value) !== stored.value);

async function check(row: Row): Promise<void> {
	const means = row.means.trim();
	if (!means || (means === row.checked && row.check)) return;
	row.checked = means;
	row.check = null;
	const given: MeaningIn = { means };
	try {
		const found = await api<MeaningOut>("POST", "/phrases/check", given);
		if (row.checked === means) row.check = found;
	} catch {
		// The check is only advice: saving says what is wrong.
		row.checked = "";
	}
}

async function save(): Promise<void> {
	busy.value = true;
	saved.value = false;
	const given: PhrasesIn = { phrases: drafts.value };
	try {
		const out = await api<PhrasesOut>("PUT", "/phrases", given);
		stored.value = JSON.stringify(out.phrases);
		error.value = "";
		saved.value = true;
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

onMounted(async () => {
	// One at a time: Home Assistant may be busy answering someone.
	for (const row of [...rows.value]) await check(row);
});
</script>

<template>
	<v-card data-test="phrases">
		<v-card-title>{{ t("phrases.own.title") }}</v-card-title>
		<v-card-text>
			<p class="mb-2">{{ t("phrases.own.intro") }}</p>
			<p class="mb-4">{{ t("phrases.own.placeholder") }}</p>
			<div v-for="item in rows" :key="item.id" class="mb-4" data-test="phrase">
				<div class="d-flex flex-wrap ga-3">
					<v-textarea
						v-model="item.says"
						:label="t('phrases.own.says')"
						:hint="t('phrases.own.saysHint')"
						rows="1"
						auto-grow
						class="field"
						data-test="says"
					/>
					<v-text-field
						v-model="item.means"
						:label="t('phrases.own.means')"
						maxlength="200"
						class="field"
						data-test="means"
						@blur="check(item)"
					/>
					<v-btn
						variant="text"
						class="mt-2"
						data-test="remove-phrase"
						@click="rows = rows.filter((r) => r.id !== item.id)"
						>{{ t("modules.sentences.remove") }}</v-btn
					>
				</div>
				<p
					v-if="item.check && item.checked === item.means.trim()"
					role="status"
					class="text-body-2"
					data-test="phrase-check"
				>
					<template v-if="item.check.ends"
						>{{ t(`modules.sentences.ends.${item.check.ends}`)
						}}{{ " " }}</template
					>
					<template v-if="item.check.again"
						>{{
							t(
								`modules.sentences.again.${item.check.tool ? "first" : "only"}`,
							)
						}}{{ " " }}</template
					>
					<template v-if="item.check.tool">{{
						t("modules.sentences.runs", { tool: item.check.tool })
					}}</template>
					<HomeAssistantSays
						v-else-if="item.check.home_assistant.length"
						:says="item.check.home_assistant"
					/>
					<template v-if="item.check.last_resort">{{
						" " +
						t(
							`modules.sentences.${item.check.home_assistant.length ? "last" : "runs"}`,
							{ tool: item.check.last_resort },
						)
					}}</template>
				</p>
			</div>
			<div class="d-flex align-center flex-wrap ga-3">
				<v-btn
					data-test="add-phrase"
					@click="rows.push(row({ says: [], means: '' }))"
					>{{ t("phrases.own.add") }}</v-btn
				>
				<v-btn
					color="primary"
					:disabled="!changed"
					:loading="busy"
					data-test="save-phrases"
					@click="save"
					>{{ t("common.save") }}</v-btn
				>
				<span v-if="saved && !changed" role="status">{{
					t("phrases.own.saved")
				}}</span>
			</div>
			<v-alert v-if="error" type="error" class="mt-3" :text="error" />
		</v-card-text>
	</v-card>
</template>

<style scoped>
.field {
	flex: 1 1 16rem;
}
</style>
