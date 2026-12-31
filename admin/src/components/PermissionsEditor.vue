<script setup lang="ts">
// Which skills and tools a character may use (design 5.1). Everything is allowed unless turned
// off here, so a skill added later is allowed too.
import { useI18n } from "vue-i18n";
import type { Permissions, SkillOut } from "../api/types";
import { useParts } from "../parts";

const props = defineProps<{ modelValue: Permissions; skills: SkillOut[] }>();
const emit = defineEmits<{ "update:modelValue": [value: Permissions] }>();
const { t } = useI18n();
const { partName } = useParts();

function denied(list: string[] | undefined, id: string): boolean {
	return (list ?? []).includes(id);
}

function toggled(list: string[] | undefined, id: string, allow: boolean) {
	const rest = (list ?? []).filter((x) => x !== id);
	return allow ? rest : [...rest, id].sort();
}

function setSkill(id: string, allow: boolean): void {
	emit("update:modelValue", {
		...props.modelValue,
		denied_skills: toggled(props.modelValue.denied_skills, id, allow),
	});
}

function setTool(id: string, allow: boolean): void {
	emit("update:modelValue", {
		...props.modelValue,
		denied_tools: toggled(props.modelValue.denied_tools, id, allow),
	});
}

/** Denied names no running module offers: kept, and shown, so nothing is lost silently. */
function unknown(): string[] {
	const skills = new Set(props.skills.map((s) => s.id));
	const tools = new Set(props.skills.flatMap((s) => s.tools.map((x) => x.id)));
	return [
		...(props.modelValue.denied_skills ?? []).filter((s) => !skills.has(s)),
		...(props.modelValue.denied_tools ?? []).filter((x) => !tools.has(x)),
	];
}
</script>

<template>
	<p class="text-body-2 mb-2">{{ t("permissions.intro") }}</p>
	<p v-if="skills.length === 0" class="text-body-2 text-medium-emphasis">
		{{ t("permissions.noSkills") }}
	</p>
	<div
		v-for="skill in skills"
		:key="skill.id"
		class="mb-2"
		:data-skill="skill.id"
	>
		<v-switch
			:model-value="!denied(modelValue.denied_skills, skill.id)"
			:label="
				skill.running
					? partName(skill.id)
					: t('permissions.notRunning', { skill: partName(skill.id) })
			"
			color="primary"
			density="compact"
			hide-details
			data-test="skill"
			@update:model-value="(v: boolean | null) => setSkill(skill.id, !!v)"
		/>
		<div class="ml-8">
			<v-checkbox
				v-for="tool in skill.tools"
				:key="tool.id"
				:model-value="tool.always || !denied(modelValue.denied_tools, tool.id)"
				:disabled="tool.always || denied(modelValue.denied_skills, skill.id)"
				density="compact"
				hide-details
				:data-tool="tool.id"
				@update:model-value="(v: boolean | null) => setTool(tool.id, !!v)"
			>
				<template #label>
					<span>
						<code>{{ tool.id }}</code>
						<span v-if="tool.description" class="text-medium-emphasis">
							— {{ tool.description }}</span
						>
						<span v-if="tool.always" class="text-medium-emphasis">
							{{ t("permissions.always") }}</span
						>
					</span>
				</template>
			</v-checkbox>
		</div>
	</div>
	<p class="text-body-2 text-medium-emphasis mt-2">
		{{ t("permissions.refusal") }}
	</p>
	<p
		v-if="unknown().length > 0"
		class="text-body-2 text-medium-emphasis"
		data-test="unknown"
	>
		{{ t("permissions.unknown", { names: unknown().join(", ") }) }}
	</p>
</template>
