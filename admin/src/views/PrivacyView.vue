<script setup lang="ts">
import { useI18n } from "vue-i18n";
import RetentionCard from "../components/RetentionCard.vue";

const { t } = useI18n();
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("app.nav.privacy") }}</h1>
	<RetentionCard />
	<i18n-t keypath="privacy.recording" tag="p" class="text-body-2">
		<template #traces
			><router-link to="/traces">{{
				t("app.nav.traces")
			}}</router-link></template
		>
	</i18n-t>
</template>
