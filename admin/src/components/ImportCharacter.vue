<script setup lang="ts">
// Importing a character archive (design 5.1): the core reads it and says what it holds before
// anything changes; on a clash the administrator adds a copy or replaces the character.
import { mdiUpload } from "@mdi/js";
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { apiUpload } from "../api/client";
import type { ArchiveSummary, CharacterOut } from "../api/types";
import { pictureName } from "../portrait";

const emit = defineEmits<{ imported: [character: CharacterOut] }>();
const { t } = useI18n();

const input = ref<HTMLInputElement | null>(null);
const file = ref<Blob | null>(null);
const summary = ref<ArchiveSummary | null>(null);
const error = ref("");
const busy = ref<"" | "new" | "replace">("");
const open = ref(false);

const credits = computed(() => {
	const meta = summary.value?.character.meta;
	if (!meta) return "";
	const parts = [
		meta.author ? t("characters.import.author", { author: meta.author }) : "",
		meta.version
			? t("characters.import.version", { version: meta.version })
			: "",
	];
	return parts.filter(Boolean).join(" · ");
});

const pictures = computed(() => {
	if (!summary.value?.portrait) return t("characters.import.noPortrait");
	const others = summary.value.portraits ?? [];
	if (others.length === 0) return t("characters.import.portrait");
	const names = others.map((name) => pictureName(t, name)).join(", ");
	return t("characters.import.expressions", { names });
});

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function choose(): void {
	input.value?.click();
}

async function chosen(event: Event): Promise<void> {
	const target = event.target as HTMLInputElement;
	const picked = target.files?.[0];
	target.value = ""; // the same file again is a new choice
	if (!picked) return;
	file.value = new Blob([picked], { type: "application/zip" });
	summary.value = null;
	error.value = "";
	open.value = true;
	try {
		summary.value = await apiUpload<ArchiveSummary>(
			"POST",
			"/character-imports/inspect",
			file.value,
		);
	} catch (err) {
		error.value = message(err);
	}
}

async function run(mode: "new" | "replace"): Promise<void> {
	if (!file.value) return;
	busy.value = mode;
	error.value = "";
	try {
		const out = await apiUpload<CharacterOut>(
			"POST",
			`/character-imports?mode=${mode}`,
			file.value,
		);
		open.value = false;
		emit("imported", out);
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = "";
	}
}
</script>

<template>
	<v-btn
		:prepend-icon="mdiUpload"
		variant="tonal"
		data-test="import"
		@click="choose"
	>
		{{ t("characters.import.button") }}
	</v-btn>
	<input
		ref="input"
		type="file"
		accept=".zip,application/zip"
		hidden
		data-test="import-file"
		@change="chosen"
	/>
	<v-dialog v-model="open" max-width="560">
		<v-card :title="t('characters.import.title')">
			<v-card-text>
				<p v-if="!summary && !error">{{ t("common.loading") }}</p>
				<template v-if="summary">
					<p class="text-h6">{{ summary.character.name }}</p>
					<p v-if="summary.character.description" class="mb-2">
						{{ summary.character.description }}
					</p>
					<p v-if="credits" class="text-body-2" data-test="import-credits">
						{{ credits }}
					</p>
					<p
						v-if="summary.character.meta?.url"
						class="text-body-2 text-break"
						data-test="import-url"
					>
						{{ summary.character.meta.url }}
					</p>
					<p class="text-body-2" data-test="import-voice">
						{{
							t("characters.import.voice", {
								voice: summary.character.voice?.name ?? "",
								language: summary.character.language ?? "",
							})
						}}
					</p>
					<v-alert
						v-if="summary.voice_offered === false"
						type="warning"
						density="compact"
						class="my-2"
						:text="t('characters.import.voiceMissing')"
					/>
					<p class="text-body-2" data-test="import-packs">
						{{
							summary.packs.length > 0
								? t("characters.import.packs", {
										packs: summary.packs.join(", "),
									})
								: t("characters.import.noPacks")
						}}
					</p>
					<p class="text-body-2" data-test="import-pictures">{{ pictures }}</p>
					<template v-if="summary.character.licence">
						<p class="text-body-2 mt-2">{{ t("characters.import.licence") }}</p>
						<pre class="licence" data-test="import-licence">{{
							summary.character.licence
						}}</pre>
					</template>
					<v-alert
						v-if="summary.problems.length > 0"
						type="error"
						density="compact"
						class="my-2 pre-line"
						data-test="import-problems"
						:text="
							t('characters.import.problems', {
								problems: summary.problems.join('\n'),
							})
						"
					/>
					<v-alert
						v-else-if="summary.clash"
						type="info"
						density="compact"
						class="my-2"
						data-test="import-clash"
						:text="
							t('characters.import.clash', {
								name: summary.clash,
								copy: summary.copy_name,
							})
						"
					/>
				</template>
				<v-alert
					v-if="error"
					type="error"
					density="compact"
					class="mt-2 pre-line"
					:text="error"
				/>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn variant="text" @click="open = false">{{
					t("common.cancel")
				}}</v-btn>
				<template v-if="summary && summary.problems.length === 0">
					<v-btn
						v-if="summary.clash"
						color="warning"
						variant="tonal"
						:loading="busy === 'replace'"
						data-test="import-replace"
						@click="run('replace')"
					>
						{{ t("characters.import.replace", { name: summary.clash }) }}
					</v-btn>
					<v-btn
						color="primary"
						:loading="busy === 'new'"
						data-test="import-new"
						@click="run('new')"
					>
						{{ t("characters.import.asNew", { name: summary.copy_name }) }}
					</v-btn>
				</template>
			</v-card-actions>
		</v-card>
	</v-dialog>
</template>

<style scoped>
.licence {
	white-space: pre-wrap;
	max-height: 10rem;
	overflow: auto;
	font-size: 0.8125rem;
}
.pre-line :deep(.v-alert__content) {
	white-space: pre-line;
}
</style>
