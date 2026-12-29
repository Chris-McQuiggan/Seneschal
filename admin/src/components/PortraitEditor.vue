<script setup lang="ts">
// Choosing a character's portrait. An existing character's is sent as soon as it is chosen; a
// new character's waits in the page (`pending`) until the character is saved. One that is saved and
// has a portrait can have pictures of its states and moods too.
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import {
	PortraitError,
	portraitPath,
	toPortrait,
	uploadPortrait,
} from "../portrait";
import ExpressionsEditor from "./ExpressionsEditor.vue";

const props = defineProps<{
	/** Null while the character is not saved yet. */
	characterId: string | null;
	name: string;
	hasPortrait: boolean;
	/** Changes whenever the portrait does, so the image is fetched again. */
	stamp: number;
	/** A chosen portrait not sent yet. */
	pending: Blob | null;
}>();
const emit = defineEmits<{
	changed: [hasPortrait: boolean];
	pending: [portrait: Blob | null];
	/** Saving must wait while an image is made ready. */
	busy: [busy: boolean];
}>();

const { t } = useI18n();
const busy = ref(false);
const error = ref("");
const file = ref<File[] | File | null>(null);
/** How many other pictures the character has, which go when the portrait does. */
const others = ref(0);
// A data: URL, which the core's content security policy allows for images.
const pendingUrl = ref("");

watch(busy, (value) => emit("busy", value));
watch(
	() => props.pending,
	(portrait) => {
		pendingUrl.value = "";
		if (!portrait) return;
		const reader = new FileReader();
		reader.addEventListener("load", () => {
			if (props.pending === portrait) pendingUrl.value = String(reader.result);
		});
		reader.readAsDataURL(portrait);
	},
	{ immediate: true },
);

function message(err: unknown): string {
	if (err instanceof PortraitError) return t(`portrait.${err.problem}`);
	return err instanceof Error ? err.message : String(err);
}

async function choose(chosen: File | File[] | null): Promise<void> {
	const picked = Array.isArray(chosen) ? chosen[0] : chosen;
	if (!picked) return;
	error.value = "";
	busy.value = true;
	try {
		const portrait = await toPortrait(picked);
		if (props.characterId === null) {
			emit("pending", portrait);
		} else {
			await uploadPortrait(props.characterId, portrait);
			emit("changed", true);
		}
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
		file.value = null;
	}
}

async function remove(): Promise<void> {
	error.value = "";
	if (props.pending) {
		emit("pending", null);
		return;
	}
	if (props.characterId === null) return;
	const asks = others.value > 0 ? "confirmRemoveAll" : "confirmRemove";
	if (!window.confirm(t(`portrait.${asks}`, { name: props.name }))) return;
	busy.value = true;
	try {
		await api<void>("DELETE", portraitPath(props.characterId));
		others.value = 0;
		emit("changed", false);
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}
</script>

<template>
	<div class="d-flex flex-wrap align-start ga-4" data-test="portrait-editor">
		<v-avatar v-if="pendingUrl || hasPortrait" size="128" rounded="lg">
			<v-img
				:src="
					pendingUrl ||
					`/api/admin${portraitPath(characterId ?? '')}?v=${stamp}`
				"
				:alt="t('characters.portraitOf', { name })"
				cover
				data-test="portrait-preview"
			/>
		</v-avatar>
		<div class="flex-grow-1">
			<p class="text-body-2 mb-2">{{ t("portrait.intro") }}</p>
			<v-file-input
				v-model="file"
				accept="image/jpeg,image/png,image/webp"
				:label="
					pending || hasPortrait ? t('portrait.replace') : t('portrait.choose')
				"
				:loading="busy"
				:disabled="busy"
				density="compact"
				prepend-icon=""
				data-test="portrait-file"
				@update:model-value="choose"
			/>
			<v-btn
				v-if="pending || hasPortrait"
				variant="text"
				color="error"
				class="px-0"
				:disabled="busy"
				data-test="portrait-remove"
				@click="remove"
				>{{ t("portrait.remove") }}</v-btn
			>
			<v-alert
				v-if="error"
				type="error"
				density="compact"
				class="mt-2"
				:text="error"
			/>
		</div>
		<div class="w-100">
			<h3 class="text-subtitle-1 mb-1">{{ t("expressions.title") }}</h3>
			<ExpressionsEditor
				v-if="characterId !== null && hasPortrait"
				:character-id="characterId"
				:name="name"
				@count="(n) => (others = n)"
			/>
			<p v-else class="text-body-2" data-test="expressions-later">
				{{ t("expressions.later") }}
			</p>
		</div>
	</div>
</template>
