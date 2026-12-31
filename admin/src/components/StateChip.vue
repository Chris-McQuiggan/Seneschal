<script setup lang="ts">
// How a part is: what was never set up is told apart from what has stopped working.
import { useI18n } from "vue-i18n";
import type { Health } from "../api/types";

defineProps<{ health: Health }>();
const { t } = useI18n();
const colour = { ok: "success", degraded: "warning", down: "error" } as const;
</script>

<template>
	<v-chip
		:color="health.needs_setup ? 'info' : colour[health.state]"
		size="small"
		label
		class="flex-shrink-0"
		>{{
			health.needs_setup
				? t("health.notSetUp")
				: t(`health.state.${health.state}`)
		}}</v-chip
	>
</template>
