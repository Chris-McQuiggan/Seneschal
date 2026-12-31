<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { PeopleOut, SettingChoiceOut } from "../api/types";
import type { Draft } from "../schemaForm";

/** A setting with something for each person, such as whose list is whose. It holds JSON: what is
 * chosen for each, by person ID. */
const props = defineProps<{
	label: string;
	hint: string;
	/** What may be chosen. */
	choices: SettingChoiceOut[];
	/** Null when they could not be read. */
	people: PeopleOut["people"][number]["person"][] | null;
	problem?: string;
}>();
const model = defineModel<Draft>({ required: true });

const { t } = useI18n();

const chosen = computed(
	() => JSON.parse(String(model.value) || "{}") as Record<string, string>,
);

/** Everybody, and after them who is gone but still has something here: what was only theirs is not
 * to be anybody's because of that, until an administrator says so. */
const rows = computed(() => {
	const known = props.people ?? [];
	const gone = Object.keys(chosen.value).filter(
		(id) => !known.some((person) => person.id === id),
	);
	return [
		...known.map(({ id, name }) => ({ id, name })),
		...gone.map((id) => ({ id, name: t("modules.personGone") })),
	];
});

/** The choices, with the one made before even when it is not among them. */
function items(id: string): { title: string; value: string }[] {
	const found = props.choices.map((c) => ({ title: c.name, value: c.value }));
	const now = chosen.value[id];
	if (now && !found.some((c) => c.value === now))
		found.push({ title: now, value: now });
	return [{ title: t("modules.none"), value: "" }, ...found];
}

function choose(id: string, value: string): void {
	const others = Object.entries(chosen.value).filter(([key]) => key !== id);
	model.value = JSON.stringify(
		Object.fromEntries(value ? [...others, [id, value]] : others),
	);
}
</script>

<template>
	<fieldset class="people mb-4">
		<legend class="text-body-1">{{ label }}</legend>
		<p v-if="hint" class="text-body-2 mb-3">{{ hint }}</p>
		<p v-if="!people" class="text-body-2" data-test="people-unread">
			{{ t("modules.peopleUnread") }}
		</p>
		<p v-else-if="!rows.length" class="text-body-2">
			<i18n-t keypath="common.noPeople">
				<template #people
					><router-link to="/people">{{
						t("app.nav.people")
					}}</router-link></template
				>
			</i18n-t>
		</p>
		<template v-else>
			<v-select
				v-for="row in rows"
				:key="row.id"
				:model-value="chosen[row.id] ?? ''"
				:label="row.name"
				:items="items(row.id)"
				:data-person="row.id"
				@update:model-value="(value: string) => choose(row.id, value)"
			/>
		</template>
		<p v-if="problem" class="text-body-2 text-error" role="alert">
			{{ problem }}
		</p>
	</fieldset>
</template>

<style scoped>
.people {
	border: 0;
	margin-inline: 0;
	padding: 0;
}
</style>
