<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { HomeAssistantSaysOut } from "../api/types";

/** What Home Assistant makes of a request, in words. */
const props = defineProps<{ says: HomeAssistantSaysOut }>();

const { t, te } = useI18n();

const action = computed(() => {
	const key = `phrases.intents.${props.says.intent}`;
	return te(key) ? t(key) : props.says.intent;
});

function listed(values: Record<string, string | undefined>): string {
	return Object.entries(values)
		.map(([name, value]) =>
			t("modules.sentences.with", { name, value: value ?? "" }),
		)
		.join(", ");
}

const line = computed(() => {
	const { status, source } = props.says;
	if (status === "silent" || status === "no_match") {
		return t(`phrases.says.${status}`);
	}
	if (source === "trigger") return t("phrases.says.trigger");
	const details = listed(props.says.values ?? {});
	const does = details ? `${action.value} (${details})` : action.value;
	if (status === "unknown") {
		const unknown = Object.values(props.says.unknown ?? {}).join(", ");
		return t("phrases.says.unknown", { does, unknown });
	}
	return t(
		source === "custom" ? "phrases.says.custom" : "phrases.says.understood",
		{ does },
	);
});
</script>

<template>
	<span>{{ line }}</span>
</template>
