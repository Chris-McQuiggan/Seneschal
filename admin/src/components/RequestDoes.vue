<script setup lang="ts">
import { useI18n } from "vue-i18n";
import type { RequestDoesOut } from "../api/types";
import HomeAssistantSays from "./HomeAssistantSays.vue";

/** What one request would do, in words. */
defineProps<{
	does: Pick<RequestDoesOut, "tool" | "home_assistant" | "last_resort">;
}>();

const { t } = useI18n();
</script>

<template>
	<span>
		<template v-if="does.tool">{{
			t("modules.sentences.runs", { tool: does.tool })
		}}</template>
		<HomeAssistantSays
			v-else-if="does.home_assistant.length"
			:says="does.home_assistant"
		/>
		<template v-if="does.last_resort">{{
			" " +
			t(`modules.sentences.${does.home_assistant.length ? "last" : "runs"}`, {
				tool: does.last_resort,
			})
		}}</template>
	</span>
</template>
