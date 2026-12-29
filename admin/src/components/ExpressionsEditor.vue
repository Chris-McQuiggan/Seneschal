<script setup lang="ts">
// A character's pictures of what it is doing and of its moods (ADR-031). The core lists the
// states, then the moods that the character's lines use. A picture is sent as soon as it is chosen.
import { mdiImageOutline } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { PictureOut, PicturesOut } from "../api/types";
import {
	PICTURE_NAME,
	PortraitError,
	pictureName,
	portraitPath,
	toPortrait,
	uploadPortrait,
} from "../portrait";

const props = defineProps<{ characterId: string; name: string }>();
/** How many pictures there are, which go when the portrait does. */
const emit = defineEmits<{ count: [pictures: number] }>();

const { t } = useI18n();
const listed = ref<PicturesOut>({ pictures: [], most: 0 });
const error = ref("");
/** The picture being chosen or sent, by its name. */
const at = ref("");
const busy = ref(false);
const another = ref("");
// Bumped when a picture changes, so its image is fetched again.
const stamp = ref(Date.now());
const input = ref<HTMLInputElement | null>(null);

const count = computed(
	() => listed.value.pictures.filter((p) => p.present).length,
);
const full = computed(() => count.value >= listed.value.most);
const anotherName = computed(() => another.value.trim());
const anotherProblem = computed(() =>
	anotherName.value === "" || PICTURE_NAME.test(anotherName.value)
		? []
		: [t("expressions.badName")],
);

function message(err: unknown): string {
	if (err instanceof PortraitError) return t(`portrait.${err.problem}`);
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	listed.value = await api<PicturesOut>(
		"GET",
		portraitPath(props.characterId, ""),
	);
	emit("count", count.value);
}

/** Runs one change, shows why it failed, and lists the pictures as they are then. */
async function change(work: () => Promise<void>): Promise<void> {
	error.value = "";
	busy.value = true;
	try {
		await work();
		stamp.value += 1;
		await load();
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}

function choose(name: string): void {
	at.value = name;
	input.value?.click();
}

async function chosen(event: Event): Promise<void> {
	const target = event.target as HTMLInputElement;
	const picked = target.files?.[0];
	target.value = ""; // the same file again is a new choice
	if (!picked) return;
	const name = at.value;
	await change(async () => {
		await uploadPortrait(props.characterId, await toPortrait(picked), name);
		if (name === anotherName.value) another.value = "";
	});
}

async function remove(picture: PictureOut): Promise<void> {
	const what = pictureName(t, picture.name);
	if (!window.confirm(t("expressions.confirmRemove", { what }))) return;
	at.value = picture.name;
	await change(() =>
		api<void>("DELETE", portraitPath(props.characterId, picture.name)),
	);
}

function about(picture: PictureOut): string {
	return picture.state
		? t(`expressions.about.${picture.name}`)
		: t("expressions.lines", { n: picture.lines }, picture.lines);
}

onMounted(() => change(async () => undefined));
</script>

<template>
	<div data-test="expressions">
		<p class="text-body-2 mb-2">{{ t("expressions.intro", { name }) }}</p>
		<v-row density="compact" tag="ul" class="pictures">
			<v-col
				v-for="p in listed.pictures"
				:key="p.name"
				tag="li"
				cols="12"
				sm="6"
				class="d-flex align-center ga-4"
				:data-test="`expression-${p.name}`"
			>
				<v-avatar size="96" rounded="lg" color="surface-light">
					<v-img
						v-if="p.present"
						:src="`/api/admin${portraitPath(characterId, p.name)}?v=${stamp}`"
						:alt="t('expressions.pictureOf', { what: pictureName(t, p.name) })"
						cover
						data-test="expression-preview"
					/>
					<v-icon v-else :icon="mdiImageOutline" />
				</v-avatar>
				<div>
					<div>{{ pictureName(t, p.name) }}</div>
					<div class="text-body-2 text-medium-emphasis">{{ about(p) }}</div>
					<v-btn
						variant="text"
						size="small"
						class="px-0 me-4"
						:loading="busy && at === p.name"
						:disabled="busy || (full && !p.present)"
						:aria-label="
							t(p.present ? 'expressions.replaceFor' : 'expressions.addFor', {
								what: pictureName(t, p.name),
							})
						"
						data-test="expression-choose"
						@click="choose(p.name)"
						>{{
							t(p.present ? "expressions.replace" : "expressions.add")
						}}</v-btn
					>
					<v-btn
						v-if="p.present"
						variant="text"
						size="small"
						color="error"
						class="px-0"
						:disabled="busy"
						:aria-label="
							t('expressions.removeFor', { what: pictureName(t, p.name) })
						"
						data-test="expression-remove"
						@click="remove(p)"
						>{{ t("expressions.remove") }}</v-btn
					>
				</div>
			</v-col>
		</v-row>
		<v-form
			class="d-flex flex-wrap align-start ga-2 mt-4"
			@submit.prevent.stop="choose(anotherName)"
		>
			<v-text-field
				v-model="another"
				:label="t('expressions.another')"
				:hint="t('expressions.anotherHint')"
				persistent-hint
				:error-messages="anotherProblem"
				density="compact"
				maxlength="32"
				autocapitalize="off"
				data-test="expression-name"
			/>
			<v-btn
				type="submit"
				variant="tonal"
				:disabled="
					busy || full || anotherName === '' || anotherProblem.length > 0
				"
				data-test="expression-another"
				>{{ t("expressions.add") }}</v-btn
			>
		</v-form>
		<p
			v-if="full && count > 0"
			class="text-body-2"
			data-test="expressions-full"
		>
			{{ t("expressions.full", { most: listed.most }) }}
		</p>
		<v-alert
			v-if="error"
			type="error"
			density="compact"
			class="mt-2"
			:text="error"
			data-test="expressions-error"
		/>
		<input
			ref="input"
			type="file"
			accept="image/jpeg,image/png,image/webp"
			hidden
			data-test="expression-file"
			@change="chosen"
		/>
	</div>
</template>

<style scoped>
.pictures {
	list-style: none;
	padding: 0;
}
</style>
