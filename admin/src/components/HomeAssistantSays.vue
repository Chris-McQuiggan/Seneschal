<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { HomeAssistantSaysOut } from "../api/types";

/** What comes of each thing that a request wants of Home Assistant, in words. */
const props = defineProps<{ says: HomeAssistantSaysOut[] }>();

const { t, te } = useI18n();

function action(intent = ""): string {
	const key = `phrases.intents.${intent}`;
	return te(key) ? t(key) : intent;
}

function listed(values: Record<string, string | undefined>): string {
	return Object.entries(values)
		.map(([name, value]) =>
			t("modules.sentences.with", { name, value: value ?? "" }),
		)
		.join(", ");
}

function unknown(says: HomeAssistantSaysOut): string {
	return Object.values(says.unknown ?? {}).join(", ");
}

/** Why it is not asked, by the end of the outcome that is said instead. */
function kept(says: HomeAssistantSaysOut): string {
	const key = `phrases.says.kept.${says.instead?.split(".").at(-1)}`;
	return t(te(key) ? key : "phrases.says.kept.other", {
		unknown: unknown(says),
	});
}

function understood(says: HomeAssistantSaysOut): string {
	if (says.status === "silent" || says.status === "no_match") {
		return t(`phrases.says.${says.status}`);
	}
	if (says.source === "trigger") return t("phrases.says.trigger");
	const details = listed(says.values ?? {});
	const name = action(says.intent);
	const does = details ? `${name} (${details})` : name;
	if (says.status === "unknown") {
		return t("phrases.says.unknown", { does, unknown: unknown(says) });
	}
	return t(
		says.source === "custom"
			? "phrases.says.custom"
			: "phrases.says.understood",
		{ does },
	);
}

const lines = computed(() =>
	props.says.flatMap((says) => {
		if (says.status === "kept") return [kept(says)];
		const asks = says.asks ? [t("phrases.says.asks", { asks: says.asks })] : [];
		return [...asks, understood(says)];
	}),
);
</script>

<template>
	<span>{{ lines.join(" ") }}</span>
</template>
