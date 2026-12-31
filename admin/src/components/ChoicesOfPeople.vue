<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { PeopleOut, SettingChoiceOut } from "../api/types";
import type { Draft } from "../schemaForm";

/** A setting that says which of several things are used, whom each is for, and whether it is
 * private, such as calendars. It holds JSON: what was chosen for each that is used. */
interface Use {
	person: string | null;
	private: boolean;
}

const props = defineProps<{
	label: string;
	hint: string;
	/** What may be used. */
	choices: SettingChoiceOut[];
	/** Null when they could not be read. */
	people: PeopleOut["people"][number]["person"][] | null;
	problem?: string;
}>();
const model = defineModel<Draft>({ required: true });

const { t } = useI18n();

const OFF = "";
const EVERYONE = "*";

const used = computed(
	() => JSON.parse(String(model.value) || "{}") as Record<string, Use>,
);

/** All there are, and after them those that are used but are not there now. */
const rows = computed(() => [
	...props.choices,
	...Object.keys(used.value)
		.filter((id) => !props.choices.some((c) => c.value === id))
		.map((id) => ({ value: id, name: id })),
]);

function whose(id: string): string {
	const use = used.value[id];
	return use ? (use.person ?? EVERYONE) : OFF;
}

/** Whom it can be for. Somebody who was removed stays until an administrator chooses otherwise, so
 * that what was private does not become everyone's. */
function items(id: string): { title: string; value: string }[] {
	const known = (props.people ?? []).map((p) => ({
		title: p.name,
		value: p.id,
	}));
	const now = used.value[id]?.person;
	if (now && !known.some((p) => p.value === now))
		known.push({
			title: t(props.people ? "modules.personGone" : "modules.personUnread"),
			value: now,
		});
	return [
		{ title: t("modules.notUsed"), value: OFF },
		{ title: t("modules.everyone"), value: EVERYONE },
		...known,
	];
}

function set(id: string, use: Use | null): void {
	const others = Object.entries(used.value).filter(([key]) => key !== id);
	model.value = JSON.stringify(
		Object.fromEntries(use ? [...others, [id, use]] : others),
	);
}

function choose(id: string, value: string): void {
	const person = value === EVERYONE ? null : value;
	const isPrivate = person !== null && (used.value[id]?.private ?? false);
	set(id, value === OFF ? null : { person, private: isPrivate });
}
</script>

<template>
	<fieldset class="uses mb-4">
		<legend class="text-body-1">{{ label }}</legend>
		<p v-if="hint" class="text-body-2 mb-3">{{ hint }}</p>
		<p v-if="!rows.length" class="text-body-2" data-test="nothing-to-use">
			{{ t("modules.nothingToUse") }}
		</p>
		<div v-for="row in rows" :key="row.value" :data-choice="row.value">
			<v-select
				:model-value="whose(row.value)"
				:label="row.name"
				:items="items(row.value)"
				@update:model-value="(value: string) => choose(row.value, value)"
			/>
			<v-switch
				v-if="used[row.value]?.person"
				:model-value="used[row.value]?.private"
				:label="t('modules.private')"
				:aria-label="t('modules.privateOf', { name: row.name })"
				:hint="t('modules.privateHint')"
				persistent-hint
				color="primary"
				inset
				class="mb-3"
				@update:model-value="
					(value: unknown) =>
						set(row.value, {
							person: used[row.value]?.person ?? null,
							private: value === true,
						})
				"
			/>
		</div>
		<p v-if="problem" class="text-body-2 text-error" role="alert">
			{{ problem }}
		</p>
	</fieldset>
</template>

<style scoped>
.uses {
	border: 0;
	margin-inline: 0;
	padding: 0;
}
</style>
