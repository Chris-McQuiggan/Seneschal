<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, ApiError } from "../api/client";
import type {
	ModuleOut,
	ModuleSettingsOut,
	PeopleOut,
	SettingChoiceOut,
} from "../api/types";
import { savedSettingsKey } from "../savedSettings";
import { CONTROL_PATTERNS, guardedAllowed } from "../controlPatterns";
import {
	CHOICE_PER_PERSON,
	CHOICES_OF_PEOPLE,
	type Draft,
	DraftError,
	type Field,
	fieldsOf,
	fromDraft,
	MODULE_CHOICE,
	toDraft,
} from "../schemaForm";
import ChoicePerPerson from "./ChoicePerPerson.vue";
import ChoicesOfPeople from "./ChoicesOfPeople.vue";

/** Settings another page edits, by module and field, with that page's route: the form links to
 * the page, so that each setting is edited in one place. */
const ELSEWHERE: Record<
	string,
	Record<
		string,
		| "calls"
		| "devices"
		| "displays"
		| "feedback"
		| "music"
		| "phrases"
		| "speech"
	>
> = {
	"core.stt.wyoming": { servers: "speech" },
	"core.tts.wyoming": { servers: "speech" },
	"core.skill.calls": { notify: "calls" },
	"core.skill.chat": { own: "phrases" },
	"core.skill.feedback": { notify: "feedback" },
	"core.skill.music_assistant": {
		room_player: "music",
		default_player: "music",
		listeners: "music",
	},
	"core.skill.timers": { room_timer_satellite: "devices" },
	"core.skill.display": { disabled_commands: "displays", tell_who: "displays" },
	"core.surface.display": {
		speaking_offset_ms: "displays",
		captions_off: "displays",
	},
	"core.skill.reminders": {
		not_shown_on: "displays",
		not_changed_on: "displays",
	},
};

const props = defineProps<{ moduleId: string }>();
const emit = defineEmits<{ saved: [module: ModuleOut] }>();

const { t, te } = useI18n();
const loaded = ref<ModuleSettingsOut | null>(null);
const drafts = ref<Record<string, Draft>>({});
const problems = ref<Record<string, string>>({});
const error = ref("");
const busy = ref(false);
/** What the running module offers for its settings, by field. */
const offered = ref<Record<string, SettingChoiceOut[]>>({});
/** Those who have something of their own in a setting; null when they could not be read. */
const people = ref<PeopleOut["people"][number]["person"][] | null>(null);
/** What saving did; empty until settings are saved. */
const saved = ref("");

const all = computed<Field[]>(() =>
	loaded.value ? fieldsOf(loaded.value.json_schema) : [],
);
const elsewhere = computed(() =>
	all.value.flatMap((field) => {
		const page = ELSEWHERE[props.moduleId]?.[field.name];
		return page ? [{ field, page }] : [];
	}),
);
/** The settings edited here. */
const fields = computed(() =>
	all.value.filter((f) => !ELSEWHERE[props.moduleId]?.[f.name]),
);

const path = computed(
	() => `/modules/${encodeURIComponent(props.moduleId)}/settings`,
);

/** Messages are keyed by module and field, with the module's dots kept as nesting. */
function message(field: Field, suffix = ""): string {
	const key = `modules.fields.${props.moduleId}.${field.name}${suffix}`;
	if (te(key)) return t(key);
	return suffix ? "" : field.title;
}

/** A select's items: the module's own, with the one chosen even when it is not among them. */
function choices(field: Field): { title: string; value: string }[] {
	const chosen = String(drafts.value[field.name] ?? "");
	const found = (offered.value[field.name] ?? []).map((c) => ({
		title: c.name,
		value: c.value,
	}));
	if (chosen && !found.some((c) => c.value === chosen))
		found.push({ title: chosen, value: chosen });
	return [{ title: t("modules.default"), value: "" }, ...found];
}

/** Ask the module what its settings may be; one that is off, or cannot say, offers nothing. */
async function offer(): Promise<void> {
	for (const field of fields.value) {
		const perPerson =
			field.format === CHOICE_PER_PERSON || field.format === CHOICES_OF_PEOPLE;
		if (field.format !== MODULE_CHOICE && !perPerson) continue;
		if (perPerson && !people.value) {
			const known = await api<PeopleOut>("GET", "/people").catch(() => null);
			people.value = known?.people.map((p) => p.person) ?? null;
		}
		try {
			offered.value[field.name] = await api<SettingChoiceOut[]>(
				"GET",
				`${path.value}/${field.name}/choices`,
			);
		} catch {
			offered.value[field.name] = [];
		}
	}
}

/** The domains denied by default that a list of control patterns allows, as a warning. */
function warning(field: Field): string {
	if (field.format !== CONTROL_PATTERNS) return "";
	const patterns = fromDraft(field, drafts.value[field.name] ?? "");
	const domains = guardedAllowed(field.defaults ?? [], patterns as string[]);
	if (!domains.length) return "";
	const items = domains
		.map((d) => (te(`modules.guarded.${d}`) ? t(`modules.guarded.${d}`) : d))
		.join(", ");
	return t("modules.guardedAllowed", { items });
}

function fill(out: ModuleSettingsOut): void {
	loaded.value = out;
	drafts.value = Object.fromEntries(
		fieldsOf(out.json_schema).map((f) => [
			f.name,
			toDraft(f, out.value[f.name]),
		]),
	);
}

async function load(): Promise<void> {
	try {
		fill(await api<ModuleSettingsOut>("GET", path.value));
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

async function save(): Promise<void> {
	problems.value = {};
	saved.value = "";
	const value: Record<string, unknown> = { ...loaded.value?.value };
	try {
		for (const field of fields.value) {
			value[field.name] = fromDraft(field, drafts.value[field.name] ?? "");
		}
	} catch (err) {
		if (err instanceof DraftError) {
			problems.value = { [err.field]: t("modules.notJson") };
			return;
		}
		throw err;
	}
	busy.value = true;
	try {
		if (elsewhere.value.length) {
			// Read again, so that what another page saved meanwhile is kept.
			const now = await api<ModuleSettingsOut>("GET", path.value);
			for (const { field } of elsewhere.value) {
				value[field.name] = now.value[field.name];
			}
		}
		const out = await api<ModuleSettingsOut>("PUT", path.value, { value });
		fill(out);
		error.value = "";
		saved.value = t(savedSettingsKey(out.module));
		emit("saved", out.module);
	} catch (err) {
		if (err instanceof ApiError && err.problems.length) {
			const found: Record<string, string> = {};
			for (const { path: where, message: what } of err.problems) {
				const field = where.split(".")[0] ?? "";
				found[field] = found[field] ? `${found[field]}; ${what}` : what;
			}
			problems.value = found;
		}
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

onMounted(async () => {
	await load();
	await offer();
});
</script>

<template>
	<div data-test="settings-form">
		<v-alert
			v-if="error"
			type="error"
			density="compact"
			class="mb-2"
			:text="error"
		/>
		<template v-if="loaded">
			<p v-if="!all.length" class="text-body-2">
				{{ t("modules.noSettings") }}
			</p>
			<p
				v-for="{ field, page } in elsewhere"
				:key="field.name"
				class="text-body-2 mb-2"
				data-test="elsewhere"
			>
				{{ message(field) }}:
				<router-link :to="{ name: page }">{{
					t("modules.setOn", { page: t(`app.nav.${page}`) })
				}}</router-link>
			</p>
			<!-- The core checks the values, so that its message shows beside the field. -->
			<form
				v-if="fields.length"
				novalidate
				@input="saved = ''"
				@submit.prevent="save"
			>
				<template v-for="field in fields" :key="field.name">
					<v-switch
						v-if="field.kind === 'boolean'"
						v-model="drafts[field.name]"
						:label="message(field)"
						:hint="message(field, 'Hint')"
						:persistent-hint="Boolean(message(field, 'Hint'))"
						:error-messages="problems[field.name]"
						:data-field="field.name"
						color="primary"
						inset
					/>
					<v-select
						v-else-if="field.format === MODULE_CHOICE"
						v-model="drafts[field.name]"
						:label="message(field)"
						:hint="message(field, 'Hint')"
						:persistent-hint="Boolean(message(field, 'Hint'))"
						:items="choices(field)"
						:error-messages="problems[field.name]"
						:data-field="field.name"
						class="mb-2"
					/>
					<ChoicePerPerson
						v-else-if="field.format === CHOICE_PER_PERSON"
						v-model="drafts[field.name]!"
						:label="message(field)"
						:hint="message(field, 'Hint')"
						:choices="offered[field.name] ?? []"
						:people="people"
						:problem="problems[field.name]"
						:data-field="field.name"
					/>
					<ChoicesOfPeople
						v-else-if="field.format === CHOICES_OF_PEOPLE"
						v-model="drafts[field.name]!"
						:label="message(field)"
						:hint="message(field, 'Hint')"
						:choices="offered[field.name] ?? []"
						:people="people"
						:problem="problems[field.name]"
						:data-field="field.name"
					/>
					<v-select
						v-else-if="field.kind === 'choice'"
						v-model="drafts[field.name]"
						:label="message(field)"
						:hint="message(field, 'Hint')"
						:persistent-hint="Boolean(message(field, 'Hint'))"
						:items="[
							...(field.nullable
								? [{ title: t('modules.default'), value: '' }]
								: []),
							...field.choices.map((c) => ({ title: c, value: c })),
						]"
						:error-messages="problems[field.name]"
						:data-field="field.name"
						class="mb-2"
					/>
					<v-textarea
						v-else-if="field.kind === 'lines' || field.kind === 'json'"
						v-model="drafts[field.name]"
						:label="message(field)"
						:hint="
							message(field, 'Hint') ||
							t(
								field.kind === 'lines'
									? 'modules.linesHint'
									: 'modules.jsonHint',
							)
						"
						persistent-hint
						:class="{ 'json-field': field.kind === 'json' }"
						:error-messages="problems[field.name]"
						:data-field="field.name"
						rows="3"
						auto-grow
						class="mb-2"
					/>
					<v-text-field
						v-else
						v-model="drafts[field.name]"
						:label="message(field)"
						:hint="
							message(field, 'Hint') ||
							(field.nullable ? t('modules.emptyIsDefault') : '')
						"
						:persistent-hint="Boolean(message(field, 'Hint')) || field.nullable"
						:type="field.kind === 'text' ? 'text' : 'number'"
						:min="field.minimum"
						:max="field.maximum"
						:error-messages="problems[field.name]"
						:data-field="field.name"
						class="mb-2"
					/>
					<v-alert
						v-if="warning(field)"
						type="warning"
						variant="tonal"
						density="compact"
						class="mb-4"
						data-test="field-warning"
						:text="warning(field)"
					/>
				</template>
				<div class="d-flex align-center ga-2">
					<v-btn
						type="submit"
						color="primary"
						:loading="busy"
						data-test="save-settings"
						>{{ t("common.save") }}</v-btn
					>
					<span v-if="saved" class="text-body-2" data-test="saved">{{
						saved
					}}</span>
				</div>
			</form>
		</template>
		<v-progress-linear v-else-if="!error" indeterminate />
	</div>
</template>

<style scoped>
.json-field :deep(textarea) {
	font-family: monospace;
}
</style>
