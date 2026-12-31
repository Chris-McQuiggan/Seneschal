<script setup lang="ts">
import { useI18n } from "vue-i18n";
import BackupCard from "../components/BackupCard.vue";
import SettingsTransferCard from "../components/SettingsTransferCard.vue";

const { t } = useI18n();
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("app.nav.backup") }}</h1>
	<BackupCard />
	<SettingsTransferCard />
</template>
