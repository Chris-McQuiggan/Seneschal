<script setup lang="ts">
// Whether a newer release is out (ADR-020 point 6): checked once a day unless switched off.
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { UpdatesOut } from "../api/types";

const { t } = useI18n();
const out = ref<UpdatesOut | null>(null);
const error = ref("");
const busy = ref("");

const checked = computed(() =>
	out.value?.state.checked_ms
		? new Date(out.value.state.checked_ms).toLocaleString()
		: "",
);

async function run(
	what: string,
	work: () => Promise<UpdatesOut>,
): Promise<void> {
	busy.value = what;
	try {
		out.value = await work();
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = "";
	}
}

function setCheck(check: boolean): Promise<void> {
	return run("setting", () =>
		api<UpdatesOut>("PUT", "/updates/settings", {
			value: { ...out.value?.value, check },
		}),
	);
}

onMounted(() => void run("loading", () => api<UpdatesOut>("GET", "/updates")));
</script>

<template>
	<v-card class="mb-4" :title="t('updates.title')" data-test="updates">
		<v-card-text>
			<v-alert
				v-if="error"
				type="error"
				density="compact"
				class="mb-2"
				:text="error"
			/>
			<template v-if="out">
				<p class="mb-2">
					{{ t("updates.current", { version: out.state.current }) }}
				</p>
				<v-alert
					v-if="out.state.newer && out.state.latest"
					type="info"
					variant="tonal"
					class="mb-2"
					data-test="newer"
				>
					{{ t("updates.newer", { version: out.state.latest.version }) }}
					<a :href="out.state.latest.url" target="_blank" rel="noopener">{{
						t("updates.notes")
					}}</a>
				</v-alert>
				<p v-else-if="out.state.latest" class="mb-2" data-test="up-to-date">
					{{ t("updates.upToDate") }}
				</p>
				<p
					v-if="out.state.problem"
					class="mb-2 text-medium-emphasis"
					data-test="problem"
				>
					{{ out.state.problem }}
				</p>
				<p v-if="checked" class="text-body-2 mb-2">
					{{ t("updates.checked", { when: checked }) }}
				</p>
				<v-switch
					:model-value="out.value.check"
					:label="t('updates.daily')"
					:hint="t('updates.dailyHint')"
					persistent-hint
					:loading="busy === 'setting'"
					color="primary"
					inset
					data-test="daily"
					@update:model-value="setCheck(Boolean($event))"
				/>
				<v-btn
					class="mt-2"
					:loading="busy === 'checking'"
					data-test="check-now"
					@click="
						run('checking', () => api<UpdatesOut>('POST', '/updates/check'))
					"
					>{{ t("updates.checkNow") }}</v-btn
				>
			</template>
		</v-card-text>
	</v-card>
</template>
