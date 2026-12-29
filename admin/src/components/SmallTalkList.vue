<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, ApiError } from "../api/client";
import type { ModuleSettingsIn, ModuleSettingsOut } from "../api/types";

/** The administrator's own small talk: what people might say, and what any character answers.
 * It is a setting of the small talk module. */
const props = defineProps<{ languages: string[] }>();

interface Entry {
	id: string;
	language: string;
	says: string[];
	replies: string[];
}
interface Row {
	id: string;
	language: string;
	/** One way to say it per line. */
	says: string;
	/** One reply per line. */
	replies: string;
}

const PATH = "/modules/core.skill.chat/settings";

const { t } = useI18n();
const rows = ref<Row[]>([]);
const stored = ref("[]");
/** Null until loaded; false when the module is switched off. */
const running = ref<boolean | null>(null);
const busy = ref(false);
const saved = ref(false);
const error = ref("");

function lines(text: string): string[] {
	return text
		.split("\n")
		.map((s) => s.trim())
		.filter(Boolean);
}

/** A name for a new entry in response packs: it only has to be new. */
function newId(): string {
	const bytes = crypto.getRandomValues(new Uint8Array(6));
	return `e${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

function row(entry: Entry): Row {
	return reactive({
		...entry,
		says: entry.says.join("\n"),
		replies: entry.replies.join("\n"),
	});
}

/** The rows as they are saved; one left empty is dropped. */
const drafts = computed<Entry[]>(() =>
	rows.value
		.filter((r) => r.says.trim() || r.replies.trim())
		.map((r) => ({
			id: r.id,
			language: r.language,
			says: lines(r.says),
			replies: lines(r.replies),
		})),
);
const changed = computed(() => JSON.stringify(drafts.value) !== stored.value);
/** The languages to choose from: those spoken, and those entries already have. */
const choices = computed(() => [
	...new Set([...props.languages, ...rows.value.map((r) => r.language)]),
]);

function take(out: ModuleSettingsOut): void {
	const own = (out.value.own ?? []) as Entry[];
	stored.value = JSON.stringify(
		own.map(({ id, language, says, replies }) => ({
			id,
			language,
			says,
			replies,
		})),
	);
	running.value = out.module.enabled;
}

function add(): void {
	rows.value.push(
		row({
			id: newId(),
			language: props.languages[0] ?? "en",
			says: [],
			replies: [],
		}),
	);
}

/** The server's reason, which for settings is in the problems it lists. */
function reason(err: unknown): string {
	if (err instanceof ApiError && err.problems.length) {
		return err.problems.map((p) => p.message).join(" ");
	}
	return err instanceof Error ? err.message : String(err);
}

async function save(): Promise<void> {
	busy.value = true;
	saved.value = false;
	const given: ModuleSettingsIn = { value: { own: drafts.value } };
	try {
		take(await api<ModuleSettingsOut>("PUT", PATH, given));
		error.value = "";
		saved.value = true;
	} catch (err) {
		error.value = reason(err);
	} finally {
		busy.value = false;
	}
}

onMounted(async () => {
	try {
		const out = await api<ModuleSettingsOut>("GET", PATH);
		take(out);
		rows.value = ((out.value.own ?? []) as Entry[]).map(row);
	} catch (err) {
		error.value = reason(err);
	}
});
</script>

<template>
	<v-card data-test="small-talk">
		<v-card-title>{{ t("phrases.talk.title") }}</v-card-title>
		<v-card-text>
			<p class="mb-2">{{ t("phrases.talk.intro") }}</p>
			<i18n-t keypath="phrases.talk.repliesHint" tag="p" class="mb-4">
				<template #characters
					><router-link to="/characters">{{
						t("app.nav.characters")
					}}</router-link></template
				>
			</i18n-t>
			<v-alert
				v-if="running === false"
				type="info"
				class="mb-4"
				data-test="talk-off"
			>
				<i18n-t keypath="phrases.talk.off">
					<template #modules
						><router-link to="/modules">{{
							t("app.nav.modules")
						}}</router-link></template
					>
				</i18n-t>
			</v-alert>
			<div
				v-for="item in rows"
				:key="item.id"
				class="d-flex flex-wrap ga-3 mb-4"
				data-test="talk"
			>
				<v-textarea
					v-model="item.says"
					:label="t('phrases.own.says')"
					:hint="t('phrases.own.saysHint')"
					rows="1"
					auto-grow
					class="field"
					data-test="talk-says"
				/>
				<v-textarea
					v-model="item.replies"
					:label="t('phrases.talk.replies')"
					rows="1"
					auto-grow
					class="field"
					data-test="talk-replies"
				/>
				<v-select
					v-if="choices.length > 1"
					v-model="item.language"
					:items="choices"
					:label="t('phrases.talk.language')"
					max-width="8rem"
				/>
				<v-btn
					variant="text"
					class="mt-2"
					data-test="remove-talk"
					@click="rows = rows.filter((r) => r.id !== item.id)"
					>{{ t("modules.sentences.remove") }}</v-btn
				>
			</div>
			<div v-if="running !== null" class="d-flex align-center flex-wrap ga-3">
				<v-btn data-test="add-talk" @click="add">{{
					t("phrases.talk.add")
				}}</v-btn>
				<v-btn
					color="primary"
					:disabled="!changed"
					:loading="busy"
					data-test="save-talk"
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
