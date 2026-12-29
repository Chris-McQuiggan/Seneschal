<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { ModuleSettingsOut, NotifierOut } from "../api/types";

/** Whom Home Assistant tells of new feedback: a setting of the feedback module. */
const PATH = "/modules/core.skill.feedback/settings";

const { t } = useI18n();
const notifiers = ref<NotifierOut[]>([]);
const chosen = ref("");
const stored = ref("");
/** Null until loaded; false when the module is switched off. */
const running = ref<boolean | null>(null);
const busy = ref(false);
const saved = ref(false);
const error = ref("");

/** Nobody, then what Home Assistant has; and the one chosen, even if it is gone. */
const items = computed(() => [
	{ title: t("feedback.tellNobody"), value: "" },
	...notifiers.value.map((n) => ({ title: n.name, value: n.entity_id })),
	...(stored.value && !notifiers.value.some((n) => n.entity_id === stored.value)
		? [{ title: stored.value, value: stored.value }]
		: []),
]);

function take(out: ModuleSettingsOut): void {
	stored.value = typeof out.value.notify === "string" ? out.value.notify : "";
	chosen.value = stored.value;
	running.value = out.module.enabled;
}

async function run(work: () => Promise<void>): Promise<void> {
	busy.value = true;
	saved.value = false;
	try {
		await work();
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

const save = (): Promise<void> =>
	run(async () => {
		const value = { notify: chosen.value };
		take(await api<ModuleSettingsOut>("PUT", PATH, { value }));
		saved.value = true;
	});

onMounted(() =>
	run(async () => {
		take(await api<ModuleSettingsOut>("GET", PATH));
		notifiers.value = await api<NotifierOut[]>("GET", "/feedback/notifiers");
	}),
);
</script>

<template>
	<v-card :title="t('feedback.tell')" data-test="feedback-notify">
		<v-card-text>
			<p class="mb-3">{{ t("feedback.tellIntro") }}</p>
			<v-alert
				v-if="running === false"
				type="info"
				class="mb-4"
				data-test="feedback-off"
			>
				<i18n-t keypath="feedback.off">
					<template #modules
						><router-link to="/modules">{{
							t("app.nav.modules")
						}}</router-link></template
					>
				</i18n-t>
			</v-alert>
			<div v-if="running !== null" class="d-flex align-center flex-wrap ga-3">
				<v-select
					v-model="chosen"
					:items="items"
					:label="t('feedback.tellWhom')"
					hide-details
					max-width="24rem"
					data-test="notify"
				/>
				<v-btn
					color="primary"
					:disabled="chosen === stored"
					:loading="busy"
					data-test="save-notify"
					@click="save"
					>{{ t("common.save") }}</v-btn
				>
				<span v-if="saved" role="status">{{ t("common.saved") }}</span>
			</div>
			<v-alert v-if="error" type="error" class="mt-3" :text="error" />
		</v-card-text>
	</v-card>
</template>
