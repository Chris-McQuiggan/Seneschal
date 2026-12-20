<script setup lang="ts">
import {
	mdiCheckCircleOutline,
	mdiDelete,
	mdiDownload,
	mdiMessageTextOutline,
	mdiPencil,
	mdiPlay,
} from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, apiBlob } from "../api/client";
import type {
	CharacterDraft,
	CharacterOut,
	ShippedCharacterOut,
	SkillOut,
	VoiceCheck,
	VoiceChecksOut,
	VoiceOption,
	VoicesOut,
} from "../api/types";
import ImportCharacter from "../components/ImportCharacter.vue";
import PermissionsEditor from "../components/PermissionsEditor.vue";
import PortraitEditor from "../components/PortraitEditor.vue";
import { player } from "../media";
import { uploadPortrait } from "../portrait";

const DEFAULT_VOICE = "en_GB-cori-medium";

const { t } = useI18n();
const characters = ref<CharacterOut[]>([]);
const voices = ref<VoiceOption[]>([]);
const listed = ref(true);
const error = ref("");
const editing = ref<string | null>(null); // a character's ID, or "" for a new one
const draft = ref<CharacterDraft>(blank());
const dialogError = ref("");
const saving = ref(false);
const previewing = ref(false);
const deleting = ref<CharacterOut | null>(null);
// The last voice check of each character, by ID, and those still running.
const checks = ref<Record<string, VoiceCheck[] | string>>({});
const checking = ref<Set<string>>(new Set());
const skills = ref<SkillOut[]>([]);
const exporting = ref<string | null>(null);
const shipped = ref<ShippedCharacterOut[]>([]);
const adding = ref<string | null>(null);
const added = ref("");
// Bumped when a portrait changes, so its image is fetched again.
const portraitStamp = ref(0);
// A portrait chosen for a character not saved yet; sent once the character is.
const pendingPortrait = ref<Blob | null>(null);
const convertingPortrait = ref(false);
// Counts the times the editor was opened, so that an image still being converted for one
// character never lands on the next.
const opened = ref(0);

function blank(): CharacterDraft {
	return {
		name: "",
		pronouns: "",
		description: "",
		accent: null,
		language: "en",
		voice: { name: DEFAULT_VOICE, speaker: null, volume: 1 },
		lore: "",
		permissions: { denied_skills: [], denied_tools: [] },
		meta: { author: "", url: "", version: "" },
		licence: "",
	};
}

function urlRule(value: string): true | string {
	return !value || /^https?:\/\/\S+$/.test(value) || t("sharing.urlInvalid");
}

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	try {
		characters.value = await api<CharacterOut[]>("GET", "/characters");
	} catch (err) {
		error.value = message(err);
	}
	try {
		const found = await api<VoicesOut>("GET", "/voices");
		voices.value = found.voices;
		listed.value = found.listed;
	} catch {
		listed.value = false;
	}
	try {
		skills.value = await api<SkillOut[]>("GET", "/skills");
	} catch {
		skills.value = [];
	}
	try {
		shipped.value = await api<ShippedCharacterOut[]>(
			"GET",
			"/shipped-characters",
		);
	} catch {
		shipped.value = [];
	}
}

/** Adds one of the characters Seneschal ships, with its packs and portrait. */
async function addShipped(id: string): Promise<void> {
	adding.value = id;
	error.value = "";
	try {
		const out = await api<CharacterOut>("POST", `/shipped-characters/${id}`);
		added.value = t("characters.cast.added", { name: out.character.name });
		await load();
	} catch (err) {
		error.value = message(err);
	} finally {
		adding.value = null;
	}
}

/** Downloads the character's archive, to keep or to share. */
async function exportCharacter(id: string): Promise<void> {
	exporting.value = id;
	try {
		const data = await apiBlob("GET", `/characters/${id}/export`);
		const url = URL.createObjectURL(data);
		const link = document.createElement("a");
		link.href = url;
		link.download = `${id}.seneschal.zip`;
		link.click();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
	} catch (err) {
		error.value = message(err);
	} finally {
		exporting.value = null;
	}
}

async function checkVoice(id: string): Promise<void> {
	checking.value = new Set([...checking.value, id]);
	try {
		const out = await api<VoiceChecksOut>(
			"POST",
			`/characters/${id}/voice-check`,
		);
		checks.value = { ...checks.value, [id]: out.checks };
	} catch (err) {
		checks.value = { ...checks.value, [id]: message(err) };
	} finally {
		const left = new Set(checking.value);
		left.delete(id);
		checking.value = left;
	}
}

function checkText(check: VoiceCheck): string {
	if (check.ready) {
		return t("characters.check.ready", { ms: check.first_audio_ms ?? 0 });
	}
	if (!check.listed) {
		return check.problem
			? t("characters.check.unreachable", { problem: check.problem })
			: t("characters.check.unlisted");
	}
	return t("characters.check.failed", { problem: check.problem ?? "" });
}

function edit(out: CharacterOut | null): void {
	dialogError.value = "";
	pendingPortrait.value = null;
	convertingPortrait.value = false;
	opened.value += 1;
	if (out === null) {
		editing.value = "";
		draft.value = blank();
		return;
	}
	const c = out.character;
	editing.value = c.id;
	draft.value = {
		name: c.name,
		pronouns: c.pronouns ?? "",
		description: c.description ?? "",
		accent: c.accent ?? null,
		language: c.language ?? "en",
		voice: {
			speaker: null,
			volume: 1,
			...(c.voice ?? { name: DEFAULT_VOICE }),
		},
		lore: c.lore ?? "",
		permissions: {
			denied_skills: [...(c.permissions?.denied_skills ?? [])],
			denied_tools: [...(c.permissions?.denied_tools ?? [])],
		},
		meta: {
			author: c.meta?.author ?? "",
			url: c.meta?.url ?? "",
			version: c.meta?.version ?? "",
		},
		licence: c.licence ?? "",
	};
}

const voiceItems = computed(() => {
	const language = (draft.value.language ?? "").split(/[-_]/)[0]?.toLowerCase();
	const fits = voices.value.filter((v) =>
		(v.languages ?? []).some((l) => l.toLowerCase().startsWith(language ?? "")),
	);
	return fits.length > 0 ? fits : voices.value;
});

const speakers = computed(
	() =>
		voices.value.find((v) => v.name === draft.value.voice?.name)?.speakers ??
		[],
);

function setVoice(name: string): void {
	draft.value = {
		...draft.value,
		voice: { ...draft.value.voice, name, speaker: null },
	};
}

async function preview(): Promise<void> {
	dialogError.value = "";
	previewing.value = true;
	try {
		const audio = await apiBlob("POST", "/voices/preview", {
			text: t("characters.previewText", {
				name: draft.value.name || "Seneschal",
			}),
			voice: draft.value.voice,
			language: draft.value.language,
		});
		await player.play(audio);
	} catch (err) {
		dialogError.value = message(err);
	} finally {
		previewing.value = false;
	}
}

async function save(): Promise<void> {
	dialogError.value = "";
	saving.value = true;
	try {
		const body: CharacterDraft = {
			...draft.value,
			accent: draft.value.accent || null,
		};
		const out = editing.value
			? await api<CharacterOut>("PUT", `/characters/${editing.value}`, body)
			: await api<CharacterOut>("POST", "/characters", body);
		if (pendingPortrait.value) {
			const id = out.character.id;
			try {
				await uploadPortrait(id, pendingPortrait.value);
			} catch (err) {
				// The character exists now: saving again must not add another.
				editing.value = id;
				await load();
				dialogError.value = t("portrait.notSaved", { reason: message(err) });
				return;
			}
			pendingPortrait.value = null;
			portraitStamp.value += 1;
		}
		editing.value = null;
		await load();
	} catch (err) {
		dialogError.value = message(err);
	} finally {
		saving.value = false;
	}
}

async function remove(): Promise<void> {
	const target = deleting.value;
	if (!target) return;
	try {
		await api<void>("DELETE", `/characters/${target.character.id}`);
		deleting.value = null;
		await load();
	} catch (err) {
		deleting.value = null;
		error.value = message(err);
	}
}

const editingOut = computed(() =>
	characters.value.find((c) => c.character.id === editing.value),
);

function portraitChanged(has: boolean): void {
	portraitStamp.value += 1;
	pendingPortrait.value = null;
	characters.value = characters.value.map((c) =>
		c.character.id === editing.value ? { ...c, portrait: has } : c,
	);
}

const open = computed({
	get: () => editing.value !== null,
	set: (value: boolean) => {
		if (!value) editing.value = null;
	},
});

onMounted(load);
</script>

<template>
	<div class="d-flex align-center flex-wrap ga-2 mb-4">
		<h1 class="text-h5 mr-auto">{{ t("characters.title") }}</h1>
		<ImportCharacter @imported="load" />
		<v-btn color="primary" data-test="add" @click="edit(null)">
			{{ t("characters.add") }}
		</v-btn>
	</div>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<v-alert
		v-if="added"
		type="success"
		class="mb-4"
		closable
		:text="added"
		data-test="cast-added"
		@click:close="added = ''"
	/>

	<v-card
		v-for="out in characters"
		:key="out.character.id"
		class="mb-4 character"
		:style="
			out.character.accent
				? { borderLeft: `6px solid ${out.character.accent}` }
				: {}
		"
		:data-character="out.character.id"
	>
		<v-card-item>
			<template v-if="out.portrait" #prepend>
				<v-avatar size="72" rounded="lg">
					<v-img
						:src="`/api/admin/characters/${out.character.id}/portrait?v=${portraitStamp}`"
						:alt="t('characters.portraitOf', { name: out.character.name })"
						cover
						data-test="portrait"
					/>
				</v-avatar>
			</template>
			<v-card-title class="d-flex align-center flex-wrap ga-2">
				{{ out.character.name }}
				<v-chip v-if="out.character.pronouns" size="x-small">
					{{ out.character.pronouns }}
				</v-chip>
				<v-chip
					size="x-small"
					variant="tonal"
					:color="out.running ? 'success' : 'error'"
				>
					{{
						out.running
							? t("characters.listening", { port: out.character.port })
							: t("characters.stopped")
					}}
				</v-chip>
			</v-card-title>
			<v-card-subtitle>
				{{
					t("characters.voiceLine", { voice: out.character.voice?.name ?? "" })
				}}
			</v-card-subtitle>
		</v-card-item>
		<v-card-text>
			<p v-if="out.character.description" class="mb-2">
				{{ out.character.description }}
			</p>
			<v-alert
				v-if="out.problem"
				type="error"
				density="compact"
				class="mb-2"
				:text="out.problem"
			/>
			<v-alert v-if="out.renamed" type="info" density="compact" class="mb-2">
				{{ t("characters.renamed") }}
				<router-link to="/setup">{{ t("characters.toSetup") }}</router-link>
			</v-alert>
			<div
				v-for="p in out.ha_problems"
				:key="p"
				class="text-body-2 text-warning"
			>
				{{ p }}
			</div>
			<template v-if="checks[out.character.id] !== undefined">
				<v-alert
					v-if="typeof checks[out.character.id] === 'string'"
					type="error"
					density="compact"
					class="mt-2"
					:text="checks[out.character.id] as string"
				/>
				<v-list v-else density="compact" class="mt-2" data-test="checks">
					<v-list-subheader>{{
						t("characters.check.heading")
					}}</v-list-subheader>
					<v-list-item
						v-for="c in checks[out.character.id] as VoiceCheck[]"
						:key="c.server"
						:title="c.server"
						:subtitle="checkText(c)"
						:base-color="c.ready ? 'success' : c.listed ? 'error' : undefined"
						:data-check="c.server"
					/>
				</v-list>
			</template>
		</v-card-text>
		<v-card-actions>
			<v-btn
				:prepend-icon="mdiCheckCircleOutline"
				variant="text"
				:loading="checking.has(out.character.id)"
				data-test="check-voice"
				@click="checkVoice(out.character.id)"
			>
				{{ t("characters.check.button") }}
			</v-btn>
			<v-spacer />
			<v-btn
				:prepend-icon="mdiDownload"
				variant="text"
				:loading="exporting === out.character.id"
				data-test="export"
				@click="exportCharacter(out.character.id)"
			>
				{{ t("characters.export") }}
			</v-btn>
			<v-btn
				:prepend-icon="mdiMessageTextOutline"
				variant="text"
				:to="{ name: 'responses', params: { id: out.character.id } }"
				data-test="responses"
			>
				{{ t("characters.responses") }}
			</v-btn>
			<v-btn
				:prepend-icon="mdiPencil"
				variant="text"
				data-test="edit"
				@click="edit(out)"
			>
				{{ t("characters.edit") }}
			</v-btn>
			<v-btn
				:prepend-icon="mdiDelete"
				variant="text"
				color="error"
				data-test="delete"
				@click="deleting = out"
			>
				{{ t("common.delete") }}
			</v-btn>
		</v-card-actions>
	</v-card>

	<v-card
		v-if="shipped.length"
		:title="t('characters.cast.title')"
		:subtitle="t('characters.cast.intro')"
		class="mb-4"
		data-test="cast"
	>
		<v-list lines="three">
			<v-list-item
				v-for="s in shipped"
				:key="s.character.id"
				:title="s.character.name"
				:subtitle="s.character.description"
				:data-shipped="s.character.id"
			>
				<template v-if="s.portrait" #prepend>
					<v-avatar size="64" rounded="lg">
						<v-img
							:src="`/api/admin/shipped-characters/${s.character.id}/portrait`"
							:alt="t('characters.portraitOf', { name: s.character.name })"
							cover
						/>
					</v-avatar>
				</template>
				<template #append>
					<v-btn
						variant="tonal"
						:loading="adding === s.character.id"
						:disabled="adding !== null"
						data-test="add-shipped"
						@click="addShipped(s.character.id)"
					>
						{{ t("characters.cast.add") }}
					</v-btn>
				</template>
			</v-list-item>
		</v-list>
	</v-card>

	<v-dialog v-model="open" max-width="720" scrollable>
		<v-card :title="editing ? t('characters.editTitle') : t('characters.add')">
			<v-card-text>
				<v-form id="character-form" @submit.prevent="save">
					<v-row dense>
						<v-col cols="12" sm="8">
							<v-text-field v-model="draft.name" :label="t('common.name')" />
						</v-col>
						<v-col cols="12" sm="4">
							<v-text-field
								v-model="draft.pronouns"
								:label="t('characters.pronouns')"
								:placeholder="t('characters.pronounsExample')"
							/>
						</v-col>
						<v-col cols="12">
							<v-text-field
								v-model="draft.description"
								:label="t('characters.description')"
								counter="280"
							/>
						</v-col>
						<v-col cols="6" sm="4">
							<v-text-field
								v-model="draft.language"
								:label="t('characters.language')"
								:hint="t('characters.languageHint')"
							/>
						</v-col>
						<v-col cols="6" sm="4">
							<v-text-field
								:model-value="draft.accent ?? '#3d5a80'"
								type="color"
								:label="t('characters.accent')"
								data-test="accent"
								@update:model-value="(v: string) => (draft.accent = v)"
							/>
						</v-col>
						<v-col cols="12" sm="8">
							<v-autocomplete
								v-if="listed && voices.length > 0"
								:model-value="draft.voice?.name"
								:items="voiceItems"
								item-title="name"
								item-value="name"
								:label="t('characters.voice')"
								data-test="voice"
								@update:model-value="setVoice"
							/>
							<v-text-field
								v-else
								:model-value="draft.voice?.name"
								:label="t('characters.voice')"
								:hint="t('characters.voiceByName')"
								persistent-hint
								data-test="voice-name"
								@update:model-value="setVoice"
							/>
						</v-col>
						<v-col cols="12" sm="4">
							<v-select
								v-if="speakers.length > 0 && draft.voice"
								v-model="draft.voice.speaker"
								:items="speakers"
								:label="t('characters.speaker')"
								clearable
							/>
						</v-col>
						<v-col cols="12" sm="8">
							<v-slider
								v-if="draft.voice"
								v-model="draft.voice.volume"
								:min="0.1"
								:max="2"
								:step="0.1"
								:label="t('characters.volume')"
								thumb-label
							/>
						</v-col>
						<v-col cols="12" sm="4">
							<v-btn
								:prepend-icon="mdiPlay"
								:loading="previewing"
								variant="tonal"
								data-test="preview"
								@click="preview"
							>
								{{ t("characters.preview") }}
							</v-btn>
						</v-col>
						<v-col cols="12">
							<v-textarea
								v-model="draft.lore"
								:label="t('characters.lore')"
								:hint="t('characters.loreHint')"
								persistent-hint
								auto-grow
								rows="4"
							/>
						</v-col>
						<v-col cols="12">
							<v-expansion-panels variant="accordion">
								<v-expansion-panel
									:title="t('permissions.title')"
									data-test="permissions"
								>
									<v-expansion-panel-text>
										<PermissionsEditor
											:model-value="draft.permissions ?? {}"
											:skills="skills"
											@update:model-value="(p) => (draft.permissions = p)"
										/>
									</v-expansion-panel-text>
								</v-expansion-panel>
								<v-expansion-panel
									:title="t('portrait.title')"
									data-test="portrait-panel"
								>
									<v-expansion-panel-text>
										<PortraitEditor
											:key="opened"
											:character-id="editing || null"
											:name="draft.name"
											:has-portrait="editingOut?.portrait ?? false"
											:stamp="portraitStamp"
											:pending="pendingPortrait"
											@changed="portraitChanged"
											@pending="(p) => (pendingPortrait = p)"
											@busy="(b) => (convertingPortrait = b)"
										/>
									</v-expansion-panel-text>
								</v-expansion-panel>
								<v-expansion-panel
									:title="t('sharing.title')"
									data-test="sharing"
								>
									<v-expansion-panel-text>
										<p class="text-body-2 mb-4">{{ t("sharing.intro") }}</p>
										<v-row v-if="draft.meta">
											<v-col cols="12" sm="6">
												<v-text-field
													v-model="draft.meta.author"
													:label="t('sharing.author')"
													maxlength="128"
													data-test="sharing-author"
												/>
											</v-col>
											<v-col cols="12" sm="6">
												<v-text-field
													v-model="draft.meta.version"
													:label="t('sharing.version')"
													:hint="t('sharing.versionHint')"
													maxlength="32"
												/>
											</v-col>
											<v-col cols="12">
												<v-text-field
													v-model="draft.meta.url"
													:label="t('sharing.url')"
													:rules="[urlRule]"
													type="url"
													maxlength="2048"
													data-test="sharing-url"
												/>
											</v-col>
											<v-col cols="12">
												<v-textarea
													v-model="draft.licence"
													:label="t('sharing.licence')"
													:hint="t('sharing.licenceHint')"
													persistent-hint
													auto-grow
													rows="2"
													data-test="sharing-licence"
												/>
											</v-col>
										</v-row>
									</v-expansion-panel-text>
								</v-expansion-panel>
							</v-expansion-panels>
						</v-col>
					</v-row>
				</v-form>
				<v-alert
					v-if="dialogError"
					type="error"
					class="mt-4"
					:text="dialogError"
				/>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn variant="text" @click="editing = null">{{
					t("common.cancel")
				}}</v-btn>
				<v-btn
					type="submit"
					form="character-form"
					color="primary"
					:loading="saving"
					:disabled="convertingPortrait"
					data-test="save"
				>
					{{ t("common.save") }}
				</v-btn>
			</v-card-actions>
		</v-card>
	</v-dialog>

	<v-dialog
		:model-value="deleting !== null"
		max-width="480"
		@update:model-value="deleting = null"
	>
		<v-card
			:title="
				t('characters.deleteTitle', { name: deleting?.character.name ?? '' })
			"
		>
			<v-card-text>{{ t("characters.deleteText") }}</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn variant="text" @click="deleting = null">{{
					t("common.cancel")
				}}</v-btn>
				<v-btn color="error" data-test="confirm-delete" @click="remove">
					{{ t("common.delete") }}
				</v-btn>
			</v-card-actions>
		</v-card>
	</v-dialog>
</template>
