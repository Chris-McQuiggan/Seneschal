<script setup lang="ts">
import { useI18n } from "vue-i18n";
import type { RequestDoesOut } from "../api/types";
import RequestDoes from "./RequestDoes.vue";

/** What each of several requests in one sentence would do. */
defineProps<{ requests: RequestDoesOut[] }>();

const { t } = useI18n();
</script>

<template>
	<div data-test="several">
		<p>
			{{ t("modules.sentences.several.intro", { count: requests.length }) }}
		</p>
		<ol class="ml-6">
			<li v-for="(request, n) in requests" :key="n">
				{{ t("modules.sentences.several.said", { said: request.said }) }}
				<RequestDoes :does="request" />
			</li>
		</ol>
	</div>
</template>
